from datetime import timedelta
from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from django.utils import timezone

from apps.emr import services as emr
from apps.inventory.services import on_hand, receive_stock
from apps.notifications.models import InAppNotification
from apps.pharmacy import services
from apps.pharmacy.models import ControlledDrugEntry
from apps.pharmacy.tasks import expiry_and_reorder_alerts
from tests.factories import ClinicFactory, DoctorFactory, DrugFactory, PatientFactory, WarehouseFactory

pytestmark = pytest.mark.django_db
D = Decimal


@pytest.fixture
def pharmacy(branch):
    return WarehouseFactory(branch=branch, kind="pharmacy")


@pytest.fixture
def pharmacist(make_user):
    return make_user("pharmacist")


def _stock(item, wh, qty=100, days=200, batch="B1"):
    receive_stock(
        item=item,
        warehouse=wh,
        quantity=qty,
        unit_cost=D("2"),
        batch_no=batch,
        expiry_date=timezone.localdate() + timedelta(days=days),
    )


@pytest.fixture
def rx(make_user, branch):
    user = make_user("doctor")
    doctor = DoctorFactory(branch=branch, user=user)
    visit = emr.open_visit(patient=PatientFactory(), doctor=doctor, clinic=ClinicFactory(branch=branch))

    def make(*items, **kw):
        lines = [{"item": i, "frequency": "bid", "duration_days": 5} for i in items]
        return emr.create_prescription(visit, user, lines, **kw)[0]

    return make


def test_partial_then_full_dispense(rx, pharmacy, pharmacist):
    drug = DrugFactory(sale_price=D("5"))
    _stock(drug, pharmacy)
    prescription = rx(drug)
    pi = prescription.items.get()
    d1 = services.dispense_prescription(prescription, pharmacist, {pi.pk: 4})
    prescription.refresh_from_db()
    assert prescription.status == "partially_dispensed" and d1.total == D("20.00")
    with pytest.raises(ValidationError):
        services.dispense_prescription(prescription, pharmacist, {pi.pk: 7})
    services.dispense_prescription(prescription, pharmacist, {pi.pk: 6})
    prescription.refresh_from_db()
    assert prescription.status == "dispensed"
    assert on_hand(drug, pharmacy) == 90


def test_dispense_uses_fefo_lines_per_batch(rx, pharmacy, pharmacist):
    drug = DrugFactory()
    _stock(drug, pharmacy, qty=4, days=30, batch="EARLY")
    _stock(drug, pharmacy, qty=50, days=300, batch="LATE")
    prescription = rx(drug)
    d = services.dispense_prescription(prescription, pharmacist, {prescription.items.get().pk: 10})
    assert [(ln.batch.batch_no, ln.quantity) for ln in d.lines.order_by("pk")] == [("EARLY", 4), ("LATE", 6)]


def test_out_of_stock_rolls_back(rx, pharmacy, pharmacist):
    drug = DrugFactory()
    _stock(drug, pharmacy, qty=3)
    prescription = rx(drug)
    with pytest.raises(ValidationError):
        services.dispense_prescription(prescription, pharmacist, {prescription.items.get().pk: 5})
    prescription.refresh_from_db()
    assert prescription.status == "active" and on_hand(drug, pharmacy) == 3


def test_controlled_needs_witness_and_is_registered(rx, pharmacy, pharmacist, make_user):
    drug = DrugFactory(is_controlled=True)
    _stock(drug, pharmacy, qty=20)
    assert ControlledDrugEntry.objects.filter(item=drug, kind="in", balance_after=20).exists()
    prescription = rx(drug)
    pi = prescription.items.get()
    with pytest.raises(ValidationError):
        services.dispense_prescription(prescription, pharmacist, {pi.pk: 2})
    with pytest.raises(ValidationError):
        services.dispense_prescription(prescription, pharmacist, {pi.pk: 2}, witness=pharmacist)
    services.dispense_prescription(prescription, pharmacist, {pi.pk: 2}, witness=make_user("nurse"))
    out = ControlledDrugEntry.objects.get(item=drug, kind="out")
    assert out.balance_after == 18 and out.patient == prescription.patient and out.prescriber == prescription.doctor


def test_otc_rules(pharmacy, pharmacist, branch):
    otc = DrugFactory(otc_allowed=True, sale_price=D("10"), vat_applicable=True)
    rx_only = DrugFactory()
    _stock(otc, pharmacy)
    _stock(rx_only, pharmacy)
    with pytest.raises(ValidationError):
        services.sell_otc(pharmacist, [(rx_only, 1)], branch)
    sale = services.sell_otc(pharmacist, [(otc, 2)], branch, customer_name="زائر")
    assert (sale.subtotal, sale.vat_amount, sale.total) == (D("20.00"), D("3.00"), D("23.00"))


def test_return_restores_batch_and_prescription(rx, pharmacy, pharmacist):
    drug = DrugFactory(sale_price=D("5"))
    _stock(drug, pharmacy)
    prescription = rx(drug)
    pi = prescription.items.get()
    d = services.dispense_prescription(prescription, pharmacist, {pi.pk: 10})
    line = d.lines.get()
    with pytest.raises(ValidationError):
        services.return_items(d, pharmacist, {line.pk: 3}, "")
    with pytest.raises(ValidationError):
        services.return_items(d, pharmacist, {line.pk: 11}, "wrong")
    ret = services.return_items(d, pharmacist, {line.pk: 3}, "Side effects")
    assert ret.total == D("15.00") and on_hand(drug, pharmacy) == 93
    d.refresh_from_db()
    prescription.refresh_from_db()
    assert d.status == "partially_returned" and prescription.status == "partially_dispensed"


def test_alert_task(pharmacy, pharmacist):
    _stock(DrugFactory(reorder_level=500), pharmacy, qty=5, days=10)
    assert expiry_and_reorder_alerts() == 2
    assert InAppNotification.objects.filter(user=pharmacist).count() == 2
