import json
from datetime import timedelta
from decimal import Decimal

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.emr import services as emr
from apps.inventory.services import on_hand, receive_stock
from apps.pharmacy.models import ControlledDrugEntry, Dispense, PharmacyReturn
from tests.factories import BranchFactory, ClinicFactory, DoctorFactory, DrugFactory, PatientFactory, WarehouseFactory

pytestmark = pytest.mark.django_db
D = Decimal


@pytest.fixture
def pharmacy(branch):
    return WarehouseFactory(branch=branch, kind="pharmacy")


def _stock(item, wh, qty=100, batch="B1"):
    receive_stock(
        item=item,
        warehouse=wh,
        quantity=qty,
        unit_cost=D("2"),
        batch_no=batch,
        expiry_date=timezone.localdate() + timedelta(days=200),
    )


@pytest.fixture
def make_rx(make_user, branch):
    doctor = DoctorFactory(branch=branch, user=make_user("doctor"))
    visit = emr.open_visit(patient=PatientFactory(), doctor=doctor, clinic=ClinicFactory(branch=branch))

    def make(*items):
        lines = [{"item": i, "frequency": "bid", "duration_days": 5} for i in items]
        return emr.create_prescription(visit, doctor.user, lines)[0]

    return make


def test_queue_and_dispense_page(client_for, make_rx, pharmacy):
    drug = DrugFactory(sale_price=D("5"))
    _stock(drug, pharmacy)
    rx = make_rx(drug)
    c = client_for("pharmacist")
    home = c.get(reverse("pharmacy:home"))
    assert rx.number in home.content.decode()
    partial = c.get(reverse("pharmacy:home"), {"q": rx.patient.mrn}, HTTP_HX_TARGET="rx-queue")
    assert rx.number in partial.content.decode()
    page = c.get(reverse("pharmacy:dispense_rx", args=[rx.pk]))
    assert page.status_code == 200
    pi = rx.items.get()
    resp = c.post(reverse("pharmacy:dispense_rx", args=[rx.pk]), {f"q_{pi.pk}": str(pi.quantity)})
    d = Dispense.objects.get()
    assert resp.url == reverse("pharmacy:dispense_detail", args=[d.pk])
    rx.refresh_from_db()
    assert rx.status == "dispensed"
    assert c.get(reverse("pharmacy:dispense_detail", args=[d.pk])).status_code == 200
    assert c.get(reverse("pharmacy:receipt", args=[d.pk]))["Content-Type"] == "application/pdf"


def test_controlled_needs_witness_through_view(client_for, make_user, make_rx, pharmacy):
    drug = DrugFactory(is_controlled=True)
    _stock(drug, pharmacy, qty=20)
    rx = make_rx(drug)
    pi = rx.items.get()
    c = client_for("pharmacist")
    c.post(reverse("pharmacy:dispense_rx", args=[rx.pk]), {f"q_{pi.pk}": "2"})
    assert not Dispense.objects.exists()
    page = c.get(reverse("pharmacy:dispense_rx", args=[rx.pk])).content.decode()
    assert 'name="witness"' in page
    witness = make_user("pharmacist")
    c.post(reverse("pharmacy:dispense_rx", args=[rx.pk]), {f"q_{pi.pk}": "2", "witness": witness.pk})
    assert Dispense.objects.get().witness == witness
    assert ControlledDrugEntry.objects.filter(kind="out", witness=witness).exists()


def test_otc_sale_search_and_return(client_for, pharmacy):
    otc = DrugFactory(
        otc_allowed=True, sale_price=D("10"), vat_applicable=True, name_ar="باراسيتامول 500", name_en="Paracetamol 500"
    )
    rx_only = DrugFactory(name_ar="باراسيتامول وريدي", name_en="Paracetamol IV")
    _stock(otc, pharmacy)
    _stock(rx_only, pharmacy, batch="B2")
    c = client_for("pharmacist")
    results = c.get(reverse("pharmacy:otc_search"), {"q": "Paracetamol"}).content.decode()
    assert "باراسيتامول 500" in results and "وريدي" not in results

    lines = json.dumps([{"item": otc.pk, "quantity": 3}, {"item": rx_only.pk, "quantity": 1}])
    c.post(reverse("pharmacy:otc"), {"lines": lines})
    assert not Dispense.objects.exists()  # a prescription-only line blocks the sale

    c.post(reverse("pharmacy:otc"), {"lines": json.dumps([{"item": otc.pk, "quantity": 3}]), "customer_name": "x"})
    sale = Dispense.objects.get()
    assert sale.kind == "otc" and sale.total == D("34.50")
    assert on_hand(otc, pharmacy) == 97

    line = sale.lines.get()
    c.post(reverse("pharmacy:return", args=[sale.pk]), {f"r_{line.pk}": "1", "reason": "Wrong strength"})
    assert PharmacyReturn.objects.get().dispense == sale
    sale.refresh_from_db()
    assert sale.status == "partially_returned"
    assert on_hand(otc, pharmacy) == 98


def test_pharmacy_pages_and_permissions(client_for, pharmacy):
    c = client_for("pharmacist")
    for name in ["home", "otc", "dispense_list", "return_list", "controlled_list", "interaction_list"]:
        assert c.get(reverse(f"pharmacy:{name}")).status_code == 200, name
    nurse = client_for("nurse")
    assert nurse.get(reverse("pharmacy:otc")).status_code == 403


def test_other_branch_dispense_hidden(client_for, make_rx, pharmacy):
    other = BranchFactory(code="B2")
    sale = Dispense.objects.create(branch=other, kind="otc", warehouse=WarehouseFactory(branch=other, kind="pharmacy"))
    c = client_for("pharmacist")
    assert c.get(reverse("pharmacy:dispense_detail", args=[sale.pk])).status_code == 404
    assert c.post(reverse("pharmacy:return", args=[sale.pk]), {}).status_code == 404


def test_api_otc_sale(client_for, pharmacy):
    item = DrugFactory(otc_allowed=True, sale_price=D("4"))
    _stock(item, pharmacy)
    c = client_for("pharmacist")
    resp = c.post(
        "/api/v1/dispenses/", {"lines": [{"item": item.pk, "quantity": "2"}]}, content_type="application/json"
    )
    assert resp.status_code == 201, resp.content
    assert resp.json()["total"] == "8.00"
    assert c.get("/api/v1/dispenses/").status_code == 200
