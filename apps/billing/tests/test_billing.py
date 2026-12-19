from datetime import timedelta
from decimal import Decimal

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.urls import reverse
from django.utils import timezone

from apps.billing import services
from apps.billing.models import (
    ChargeItem,
    InsuranceCompany,
    InsurancePlan,
    Invoice,
    PatientInsurance,
    PreAuthorization,
    PriceList,
    Refund,
    ServiceItem,
    ServicePriceItem,
)
from apps.emr import services as emr
from tests.factories import ClinicFactory, DoctorFactory, PatientFactory

pytestmark = pytest.mark.django_db
D = Decimal
TODAY = timezone.localdate()


@pytest.fixture
def visit_for(branch):
    def make(patient=None, doctor=None, **doctor_kw):
        doctor = doctor or DoctorFactory(branch=branch, **doctor_kw)
        return emr.open_visit(patient=patient or PatientFactory(), doctor=doctor, clinic=ClinicFactory(branch=branch))

    return make


@pytest.fixture
def plan():
    company = InsuranceCompany.objects.create(code="TAW", name_ar="التعاونية", name_en="Tawuniya")
    return InsurancePlan.objects.create(company=company, name="B", coinsurance_percent=D("20"))


def _insure(patient, plan):
    return PatientInsurance.objects.create(
        patient=patient,
        plan=plan,
        member_no="M-1",
        valid_from=TODAY - timedelta(days=30),
        valid_to=TODAY + timedelta(days=300),
    )


def _service(code="ECG", price="100", category="procedure", vat=True):
    return ServiceItem.objects.create(code=code, name_ar=code, category=category, price=D(price), vat_applicable=vat)


def _charge(inv, service, qty=1):
    return services.raise_charge(
        branch=inv.branch,
        patient=inv.patient,
        category=service.category,
        code=service.code,
        description=service.name,
        price=service.price,
        quantity=qty,
        vat_applicable=service.vat_applicable,
        invoice=inv,
    )


def test_visit_raises_consultation_on_draft_with_vat(visit_for, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        visit = visit_for(consultation_fee=200)
    inv = Invoice.objects.get(patient=visit.patient)
    assert inv.status == "draft" and inv.visit == visit
    assert inv.lines.get().code == "CONSULT"
    assert (inv.net, inv.vat_amount, inv.total, inv.patient_share) == (D("200"), D("30"), D("230"), D("230"))


def test_saudi_patients_pay_no_vat_on_services(visit_for, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        visit = visit_for(patient=PatientFactory(nationality="سعودي"), consultation_fee=200)
    assert Invoice.objects.get(patient=visit.patient).vat_amount == 0


def test_follow_up_fee_within_window(visit_for, branch, django_capture_on_commit_callbacks):
    patient = PatientFactory()
    doctor = DoctorFactory(branch=branch, consultation_fee=300, follow_up_fee=100)
    with django_capture_on_commit_callbacks(execute=True):
        visit_for(patient=patient, doctor=doctor)
    with django_capture_on_commit_callbacks(execute=True):
        second = visit_for(patient=patient, doctor=doctor)
    assert ChargeItem.objects.get(source_id=second.pk, source_type="emr.visit").code == "FOLLOWUP"


def test_insurance_split_cap_and_exclusions(plan, branch):
    patient = PatientFactory()
    _insure(patient, plan)
    plan.max_patient_share = D("50")
    plan.excluded_categories = ["other"]
    plan.save()
    inv = services.open_draft_invoice(patient, branch)
    assert inv.kind == "insurance"
    _charge(inv, _service("MRI", "1000", vat=False))
    inv.refresh_from_db()
    # 20% of 1000 is 200, but the per-invoice cap keeps the patient at 50.
    assert (inv.patient_share, inv.insurer_share) == (D("50"), D("950"))
    _charge(inv, _service("COPY", "30", category="other", vat=False))
    inv.refresh_from_db()
    assert inv.patient_share == D("80")  # excluded services are fully on the patient


def test_annual_limit_moves_excess_to_patient(plan, branch, admin_user):
    plan.annual_limit = D("500")
    plan.save()
    patient = PatientFactory()
    _insure(patient, plan)
    first = services.open_draft_invoice(patient, branch)
    _charge(first, _service("A", "500", vat=False))
    services.issue_invoice(first, admin_user)
    first.refresh_from_db()
    assert first.insurer_share == D("400")
    second = Invoice.objects.create(branch=branch, patient=patient, kind="insurance", policy=first.policy)
    _charge(second, _service("B", "500", vat=False))
    second.refresh_from_db()
    assert second.insurer_share == D("100")
    assert second.patient_share == D("400")


def test_insurer_price_list_wins(plan, branch):
    pl = PriceList.objects.create(name_ar="أسعار التعاونية")
    ServicePriceItem.objects.create(price_list=pl, kind="procedure", code="ECG", price=D("80"))
    plan.company.price_list = pl
    plan.company.save()
    patient = PatientFactory()
    policy = _insure(patient, plan)
    inv = services.open_draft_invoice(patient, branch)
    line = _charge(inv, _service("ECG", "100", vat=False))
    line.refresh_from_db()
    assert line.unit_price == D("80")
    services.set_payer(inv, None, None)
    line.refresh_from_db()
    assert line.unit_price == D("100")
    services.set_payer(inv, None, policy)
    line.refresh_from_db()
    assert line.unit_price == D("80")


def test_preauth_required_above_threshold(plan, branch, admin_user):
    plan.preauth_above = D("300")
    plan.save()
    patient = PatientFactory()
    policy = _insure(patient, plan)
    inv = services.open_draft_invoice(patient, branch)
    _charge(inv, _service("CT", "1000", vat=False))
    with pytest.raises(ValidationError):
        services.issue_invoice(inv, admin_user)
    pa = PreAuthorization.objects.create(
        branch=branch, patient=patient, policy=policy, services="CT", requested_amount=D("800")
    )
    services.decide_preauth(pa, admin_user, D("600"), "APR-9")
    inv.preauth = pa
    inv.save()
    services.issue_invoice(inv, admin_user)
    inv.refresh_from_db()
    pa.refresh_from_db()
    assert inv.insurer_share == D("600") and inv.patient_share == D("400")
    assert pa.status == "used"


def test_discount_needs_manager_above_limit(make_user, branch):
    cashier, manager = make_user("cashier"), make_user("complex_manager")
    inv = services.open_draft_invoice(PatientFactory(), branch)
    _charge(inv, _service("X", "1000", vat=False))
    with pytest.raises(ValidationError):
        services.apply_discount(inv, cashier, D("50"))  # no reason
    services.apply_discount(inv, cashier, D("50"), "Staff family")
    with pytest.raises(ValidationError):
        services.apply_discount(inv, cashier, D("200"), "Too much")
    with pytest.raises(PermissionDenied):
        services.apply_discount(inv, make_user("nurse"), D("10"), "x")
    services.apply_discount(inv, manager, D("200"), "Charity case")
    inv.refresh_from_db()
    assert inv.discount == D("200") and inv.total == D("800")


def test_split_payment_shift_and_refund(make_user, branch):
    cashier, manager = make_user("cashier"), make_user("complex_manager")
    inv = services.open_draft_invoice(PatientFactory(), branch)
    _charge(inv, _service("X", "100", vat=True))
    with pytest.raises(ValidationError):
        services.record_payments(inv, cashier, [{"method": "cash", "amount": "115"}])  # no shift
    shift = services.open_shift(cashier, branch, D("200"))
    with pytest.raises(ValidationError):
        services.record_payments(inv, cashier, [{"method": "cash", "amount": "200"}])  # more than due
    services.record_payments(
        inv, cashier, [{"method": "cash", "amount": "50"}, {"method": "card", "amount": "65", "reference": "A1"}]
    )
    inv.refresh_from_db()
    assert inv.status == "paid" and inv.balance == 0

    refund = services.request_refund(inv, cashier, D("40"), "Service not done")
    with pytest.raises(ValidationError):
        services.request_refund(inv, cashier, D("80"), "Again")  # only 75 left to refund
    with pytest.raises(PermissionDenied):
        services.decide_refund(refund, cashier)
    services.decide_refund(refund, manager)
    services.pay_refund(refund, cashier)
    inv.refresh_from_db()
    assert inv.refunded_amount == D("40") and inv.balance == 0 and inv.refundable == D("75")

    services.close_shift(shift, cashier, D("209"))
    shift.refresh_from_db()
    assert shift.expected_cash == D("210")  # 200 float + 50 cash - 40 refund
    assert shift.difference == D("-1")


def test_lab_charges_follow_the_order(admin_user, branch, django_capture_on_commit_callbacks):
    from apps.laboratory import services as lab
    from apps.laboratory.models import LabTest

    t1 = LabTest.objects.create(code="CBC", name_ar="صورة دم", price=D("60"))
    t2 = LabTest.objects.create(code="GLU", name_ar="سكر", price=D("25"))
    patient = PatientFactory()
    with django_capture_on_commit_callbacks(execute=True):
        order = lab.create_lab_order(patient=patient, user=admin_user, tests=[t1, t2], branch=branch)
    inv = Invoice.objects.get(patient=patient)
    assert inv.net == D("85")
    with django_capture_on_commit_callbacks(execute=True):
        lab.cancel_order(order, admin_user, "Duplicate")
    inv.refresh_from_db()
    assert inv.net == 0
    assert ChargeItem.objects.filter(status="cancelled").count() == 2


def test_otc_sale_invoice_and_return_refund(make_user, branch, django_capture_on_commit_callbacks):
    from apps.inventory.services import receive_stock
    from apps.pharmacy import services as ph
    from tests.factories import DrugFactory, WarehouseFactory

    wh = WarehouseFactory(branch=branch, kind="pharmacy")
    drug = DrugFactory(otc_allowed=True, sale_price=D("10"), vat_applicable=True)
    receive_stock(
        item=drug, warehouse=wh, quantity=50, unit_cost=D("4"), batch_no="B", expiry_date=TODAY + timedelta(days=300)
    )
    pharmacist, cashier = make_user("pharmacist"), make_user("cashier")
    with django_capture_on_commit_callbacks(execute=True):
        sale = ph.sell_otc(pharmacist, [(drug, 3)], branch, customer_name="زائر")
    inv = Invoice.objects.get(notes=sale.number)
    assert inv.status == "issued" and inv.total == sale.total == D("34.50")
    services.open_shift(cashier, branch)
    services.record_payments(inv, cashier, [{"method": "cash", "amount": "34.50"}])
    with django_capture_on_commit_callbacks(execute=True):
        ph.return_items(sale, pharmacist, {sale.lines.get().pk: D("1")}, "Wrong item")
    refund = Refund.objects.get(invoice=inv)
    assert refund.amount == D("11.50") and refund.status == "requested"


def test_claim_cycle(plan, branch, admin_user, make_user):
    patient = PatientFactory()
    _insure(patient, plan)
    invs = []
    for price in ("100", "300"):
        inv = Invoice.objects.create(
            branch=branch, patient=patient, kind="insurance", policy=PatientInsurance.objects.get(patient=patient)
        )
        _charge(inv, _service(f"S{price}", price, vat=False))
        services.issue_invoice(inv, admin_user)
        invs.append(inv)
    claim = services.build_claim(plan.company, branch, TODAY, TODAY, admin_user)
    assert claim.claimed_amount == D("320")
    with pytest.raises(ValidationError):
        services.build_claim(plan.company, branch, TODAY, TODAY, admin_user)  # nothing left
    services.submit_claim(claim, admin_user)
    first, second = claim.lines.order_by("pk")
    with pytest.raises(ValidationError):
        services.record_claim_response(claim, admin_user, {second.pk: (D("100"), "")})  # reason needed
    services.record_claim_response(claim, admin_user, {second.pk: (D("100"), "Not medically necessary")})
    claim.refresh_from_db()
    assert claim.approved_amount == D("180") and claim.rejected_amount == D("140")
    services.record_claim_payment(claim, admin_user, D("180"), "TRX-1")
    claim.refresh_from_db()
    assert claim.status == "paid"
    with pytest.raises(ValidationError):
        services.cancel_invoice(invs[0], admin_user, "test")  # claimed invoices stay


def test_cancel_releases_charges(admin_user, branch):
    inv = services.open_draft_invoice(PatientFactory(), branch)
    _charge(inv, _service())
    services.issue_invoice(inv, admin_user)
    services.cancel_invoice(inv, admin_user, "Wrong patient")
    assert inv.status == "cancelled"
    assert ChargeItem.objects.get().status == "pending"


def test_zatca_qr_round_trip(admin_user, branch):
    from apps.core.models import ClinicSettings

    cs = ClinicSettings.load()
    cs.tax_number = "300000000000003"
    cs.save()
    inv = services.open_draft_invoice(PatientFactory(), branch)
    _charge(inv, _service(price="100"))
    services.issue_invoice(inv, admin_user)
    data = services.decode_tlv(services.zatca_tlv(inv))
    assert data[2] == "300000000000003"
    assert data[4] == "115.00" and data[5] == "15.00"
    assert data[3].endswith("Z")


# --- views -----------------------------------------------------------------------------------------------------


def test_cashier_flow_through_views(client_for, branch, django_capture_on_commit_callbacks):
    patient = PatientFactory()
    with django_capture_on_commit_callbacks(execute=True):
        emr.open_visit(
            patient=patient,
            doctor=DoctorFactory(branch=branch, consultation_fee=100),
            clinic=ClinicFactory(branch=branch),
        )
    c = client_for("cashier")
    assert c.get(reverse("billing:cashier")).status_code == 200
    c.post(reverse("billing:shift_open"), {"opening_float": "100"})
    inv = Invoice.objects.get(patient=patient)
    page = c.get(reverse("billing:invoice_detail", args=[inv.pk]))
    assert page.status_code == 200 and inv.number in page.content.decode()
    assert c.get(reverse("billing:invoice_pay", args=[inv.pk])).status_code == 200
    resp = c.post(
        reverse("billing:invoice_pay", args=[inv.pk]),
        {"method_0": "cash", "amount_0": "60", "method_1": "card", "amount_1": "55", "ref_1": "77"},
    )
    assert resp.status_code == 302
    inv.refresh_from_db()
    assert inv.status == "paid" and inv.payments.count() == 2
    assert c.get(reverse("billing:invoice_pdf", args=[inv.pk]))["Content-Type"] == "application/pdf"
    pay = inv.payments.first()
    assert c.get(reverse("billing:receipt_pdf", args=[pay.pk]))["Content-Type"] == "application/pdf"
    shift = services.current_shift(c.user)
    c.post(reverse("billing:shift_close", args=[shift.pk]), {"counted_cash": "160"})
    shift.refresh_from_db()
    assert shift.status == "closed" and shift.difference == 0
    assert c.get(reverse("billing:shift_detail", args=[shift.pk])).status_code == 200


def test_invoice_actions_and_patient_tab(client_for, admin_client, branch, plan):
    patient = PatientFactory()
    policy = _insure(patient, plan)
    svc = _service("DRESS", "50", vat=False)
    c = client_for("cashier")
    resp = c.get(reverse("billing:invoice_from_patient", args=[patient.pk]))
    inv = Invoice.objects.get(patient=patient)
    assert resp.url == reverse("billing:invoice_detail", args=[inv.pk])
    c.post(reverse("billing:invoice_action", args=[inv.pk, "add"]), {"service": svc.pk, "quantity": "2"})
    inv.refresh_from_db()
    assert inv.kind == "insurance" and inv.net == D("100") and inv.patient_share == D("20")
    c.post(reverse("billing:invoice_action", args=[inv.pk, "payer"]), {"policy": ""})
    inv.refresh_from_db()
    assert inv.kind == "cash" and inv.patient_share == D("100")
    c.post(reverse("billing:invoice_action", args=[inv.pk, "payer"]), {"policy": policy.pk})
    c.post(reverse("billing:invoice_action", args=[inv.pk, "issue"]))
    inv.refresh_from_db()
    assert inv.status == "issued"
    tab = admin_client.get(reverse("patients:tab", args=[patient.pk, "billing"]))
    assert tab.status_code == 200 and inv.number in tab.content.decode()
    for name in [
        "invoice_list",
        "payment_list",
        "refund_list",
        "shift_list",
        "serviceitem_list",
        "pricelist_list",
        "company_list",
        "plan_list",
        "policy_list",
        "preauth_list",
        "claim_list",
        "claim_build",
    ]:
        assert admin_client.get(reverse(f"billing:{name}")).status_code == 200, name
    assert client_for("nurse").get(reverse("billing:cashier")).status_code == 403


def test_claim_views(admin_client, branch, plan):
    patient = PatientFactory()
    policy = _insure(patient, plan)
    inv = Invoice.objects.create(branch=branch, patient=patient, kind="insurance", policy=policy)
    _charge(inv, _service("S", "200", vat=False))
    services.issue_invoice(inv, admin_client.user)
    data = {"company": plan.company.pk, "date_from": TODAY.isoformat(), "date_to": TODAY.isoformat()}
    preview = admin_client.post(reverse("billing:claim_build"), data)
    assert inv.number in preview.content.decode()
    resp = admin_client.post(reverse("billing:claim_build"), data | {"confirm": "1"})
    claim = Invoice.objects.get(pk=inv.pk).claim_line.claim
    assert resp.url == reverse("billing:claim_detail", args=[claim.pk])
    assert admin_client.get(resp.url).status_code == 200
    admin_client.post(reverse("billing:claim_action", args=[claim.pk, "submit"]))
    line = claim.lines.get()
    admin_client.post(
        reverse("billing:claim_action", args=[claim.pk, "response"]), {f"a_{line.pk}": "100", f"r_{line.pk}": "Partial"}
    )
    claim.refresh_from_db()
    assert claim.approved_amount == D("100")
    xlsx = admin_client.get(reverse("billing:claim_export", args=[claim.pk]))
    assert xlsx["Content-Type"].startswith("application/vnd.openxmlformats")


def test_api_invoices_branch_scoped(client_for, branch):
    from tests.factories import BranchFactory

    mine = services.open_draft_invoice(PatientFactory(), branch)
    services.open_draft_invoice(PatientFactory(), BranchFactory(code="Z9"))
    rows = client_for("cashier").get("/api/v1/invoices/").json()
    rows = rows.get("results", rows)
    assert [r["number"] for r in rows] == [mine.number]
