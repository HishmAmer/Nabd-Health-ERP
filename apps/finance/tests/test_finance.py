from datetime import timedelta
from decimal import Decimal

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.urls import reverse
from django.utils import timezone

from apps.billing import services as billing
from apps.billing.models import ServiceItem
from apps.finance import selectors, services
from apps.finance.models import Account, FiscalPeriod, JournalEntry, Voucher
from tests.factories import PatientFactory

pytestmark = pytest.mark.django_db
D = Decimal
TODAY = timezone.localdate()


def bal(key, branch=None):
    return selectors.balance_of(key, branch)


def _invoice(branch, price="100", vat=True, category="procedure"):
    svc = ServiceItem.objects.create(
        code=f"S{price}{category}", name_ar="خدمة", category=category, price=D(price), vat_applicable=vat
    )
    inv = billing.open_draft_invoice(PatientFactory(), branch)
    billing.raise_charge(
        branch=branch,
        patient=inv.patient,
        category=svc.category,
        code=svc.code,
        description=svc.name,
        price=svc.price,
        vat_applicable=vat,
        invoice=inv,
    )
    return inv


def test_default_chart_is_loaded():
    assert Account.objects.filter(system_key="VAT_OUTPUT", is_postable=True).exists()
    assert not Account.objects.get(code="1").is_postable


def test_post_entry_rules(branch, admin_user):
    with pytest.raises(ValidationError):
        services.post_entry(
            branch=branch, description="x", lines=[{"account": "CASH", "debit": 10}, {"account": "BANK", "credit": 9}]
        )
    with pytest.raises(ValidationError):  # group accounts take no entries
        services.post_entry(
            branch=branch,
            description="x",
            lines=[{"account": Account.objects.get(code="11"), "debit": 5}, {"account": "BANK", "credit": 5}],
        )
    e = services.post_entry(
        branch=branch,
        description="ok",
        lines=[{"account": "CASH", "debit": 10}, {"account": "BANK", "credit": 10}],
        source=("test", 1),
    )
    again = services.post_entry(
        branch=branch,
        description="ok",
        lines=[{"account": "CASH", "debit": 10}, {"account": "BANK", "credit": 10}],
        source=("test", 1),
    )
    assert e == again  # idempotent per source
    # A negative amount lands on the other side.
    neg = services.post_entry(
        branch=branch,
        description="neg",
        lines=[{"account": "CASH", "debit": -4}, {"account": "CASH_OVER_SHORT", "credit": -4}],
    )
    assert neg.lines.get(account__system_key="CASH").credit == D("4")
    rev = services.reverse_entry(e, admin_user, reason="test")
    assert rev.reversal_of == e and bal("CASH") == D("-4")


def test_closed_period_blocks_posting(branch, admin_user):
    period = FiscalPeriod.for_date(TODAY)
    services.close_period(period, admin_user)
    with pytest.raises(ValidationError):
        services.post_entry(
            branch=branch, description="x", lines=[{"account": "CASH", "debit": 1}, {"account": "BANK", "credit": 1}]
        )
    services.reopen_period(period, admin_user)
    services.post_entry(
        branch=branch, description="x", lines=[{"account": "CASH", "debit": 1}, {"account": "BANK", "credit": 1}]
    )


def test_period_close_order_and_permission(make_user, admin_user):
    last = TODAY.replace(day=1) - timedelta(days=1)
    earlier, current = FiscalPeriod.for_date(last), FiscalPeriod.for_date(TODAY)
    with pytest.raises(ValidationError):
        services.close_period(current, admin_user)  # earlier month still open
    with pytest.raises(PermissionDenied):
        services.close_period(earlier, make_user("cashier"))
    services.close_period(earlier, admin_user)
    services.close_period(current, admin_user)
    with pytest.raises(ValidationError):
        services.reopen_period(earlier, admin_user)  # later month still closed


def test_billing_cycle_posts_balanced_entries(branch, make_user, django_capture_on_commit_callbacks):
    cashier, manager = make_user("cashier"), make_user("complex_manager")
    inv = _invoice(branch, "200")
    with django_capture_on_commit_callbacks(execute=True):
        billing.apply_discount(inv, cashier, D("20"), "Staff")
        billing.issue_invoice(inv, cashier)
    # 200 gross, 20 discount, 27 VAT on 180 → patient owes 207
    assert bal("AR_PATIENTS") == D("207")
    assert bal("REV_PROCEDURE") == D("-200") and bal("DISCOUNTS") == D("20") and bal("VAT_OUTPUT") == D("-27")
    with django_capture_on_commit_callbacks(execute=True):
        shift = billing.open_shift(cashier, branch)
        billing.record_payments(
            inv, cashier, [{"method": "cash", "amount": "107"}, {"method": "card", "amount": "100", "reference": "X"}]
        )
    assert bal("AR_PATIENTS") == 0 and bal("CASH") == D("107") and bal("CARD") == D("100")
    refund = billing.request_refund(inv, cashier, D("23"), "Partial service")
    billing.decide_refund(refund, manager)
    with django_capture_on_commit_callbacks(execute=True):
        billing.pay_refund(refund, cashier)
        billing.close_shift(shift, cashier, D("83"))  # expected 84 → one short
    assert bal("CASH") == D("83")
    assert bal("VAT_OUTPUT") == D("-24")  # 3 of the refund was VAT
    assert bal("CASH_OVER_SHORT") == D("1")
    rows, totals = selectors.trial_balance(branch, TODAY, TODAY)
    assert totals["md"] == totals["mc"]


def test_insurance_claim_entries(branch, admin_user, django_capture_on_commit_callbacks):
    from apps.billing.models import InsuranceCompany, InsurancePlan, Invoice, PatientInsurance

    company = InsuranceCompany.objects.create(code="BUPA", name_ar="بوبا")
    plan = InsurancePlan.objects.create(company=company, name="A", coinsurance_percent=D("10"))
    patient = PatientFactory()
    policy = PatientInsurance.objects.create(patient=patient, plan=plan, member_no="1", valid_to=TODAY)
    inv = Invoice.objects.create(branch=branch, patient=patient, kind="insurance", policy=policy)
    billing.raise_charge(
        branch=branch,
        patient=patient,
        category="lab",
        code="CBC",
        description="CBC",
        price=500,
        vat_applicable=False,
        invoice=inv,
    )
    with django_capture_on_commit_callbacks(execute=True):
        billing.issue_invoice(inv, admin_user)
    assert bal("AR_INSURANCE") == D("450") and bal("REV_LAB") == D("-500")
    claim = billing.build_claim(company, branch, TODAY, TODAY, admin_user)
    billing.submit_claim(claim, admin_user)
    line = claim.lines.get()
    with django_capture_on_commit_callbacks(execute=True):
        billing.record_claim_response(claim, admin_user, {line.pk: (D("400"), "Partly covered")})
    assert bal("CLAIM_REJECTIONS") == D("50")
    with django_capture_on_commit_callbacks(execute=True):  # a corrected response replaces the first one
        billing.record_claim_response(claim, admin_user, {line.pk: (D("420"), "Partly covered")})
    assert bal("CLAIM_REJECTIONS") == D("30")
    with django_capture_on_commit_callbacks(execute=True):
        billing.record_claim_payment(claim, admin_user, D("420"))
    assert bal("AR_INSURANCE") == 0 and bal("BANK") == D("420")


def test_purchase_and_pharmacy_entries(branch, admin_user, make_user, django_capture_on_commit_callbacks):
    from apps.inventory import services as inv
    from apps.inventory.models import PurchaseOrder
    from apps.pharmacy import services as ph
    from tests.factories import DrugFactory, SupplierFactory, WarehouseFactory

    wh = WarehouseFactory(branch=branch, kind="pharmacy")
    drug = DrugFactory(otc_allowed=True, sale_price=D("10"))
    po = PurchaseOrder.objects.create(branch=branch, supplier=SupplierFactory(), warehouse=wh, status="approved")
    line = po.lines.create(item=drug, quantity=10, unit_price=D("4"), vat_rate=D("15"))
    with django_capture_on_commit_callbacks(execute=True):
        grn = inv.create_receipt(
            po,
            admin_user,
            [{"order_line": line, "quantity": 10, "batch_no": "B", "expiry_date": TODAY + timedelta(days=300)}],
        )
        inv.post_receipt(grn, admin_user)
    assert bal("INVENTORY") == D("40") and bal("GRNI") == D("-40")
    with django_capture_on_commit_callbacks(execute=True):
        sinv = inv.invoice_from_receipt(grn, "S-77")
        inv.post_invoice(sinv, admin_user)
        inv.pay_supplier(supplier=po.supplier, amount=sinv.total, user=admin_user, invoice=sinv, branch=branch)
    assert bal("GRNI") == 0 and bal("VAT_INPUT") == D("6") and bal("AP") == 0 and bal("BANK") == D("-46")
    with django_capture_on_commit_callbacks(execute=True):
        sale = ph.sell_otc(make_user("pharmacist"), [(drug, 3)], branch)
    assert bal("COGS") == D("12") and bal("INVENTORY") == D("28")
    with django_capture_on_commit_callbacks(execute=True):
        ph.return_items(sale, admin_user, {sale.lines.get().pk: D("1")}, "Wrong")
    assert bal("COGS") == D("8") and bal("INVENTORY") == D("32")
    assert selectors.balance_sheet(branch)["balanced"]


def test_voucher_and_reports(admin_client, branch):
    rent = Account.objects.get(code="5204")
    v = Voucher.objects.create(
        branch=branch,
        kind="payment",
        party="المالك",
        amount=D("5000"),
        cash_account=Account.objects.get(system_key="BANK"),
        counter_account=rent,
        description="إيجار شهر",
    )
    admin_client.post(reverse("finance:voucher_post", args=[v.pk]))
    v.refresh_from_db()
    assert v.status == "posted" and v.entry.total == D("5000")
    inc = selectors.income_statement(branch, TODAY, TODAY)
    assert inc["total_expenses"] == D("5000") and inc["net"] == D("-5000")
    for name in [
        "home",
        "trial_balance",
        "income",
        "balance_sheet",
        "vat",
        "ledger",
        "account_list",
        "journal_list",
        "voucher_list",
        "costcenter_list",
        "period_list",
    ]:
        assert admin_client.get(reverse(f"finance:{name}")).status_code == 200, name
    ledger = admin_client.get(reverse("finance:ledger_for", args=[rent.pk]))
    assert v.entry.number in ledger.content.decode()
    for name in ["trial_balance", "income", "balance_sheet"]:
        xlsx = admin_client.get(reverse(f"finance:{name}") + "?export=xlsx")
        assert xlsx["Content-Type"].startswith("application/vnd.openxmlformats")
    assert admin_client.get(reverse("finance:trial_balance") + "?export=pdf")["Content-Type"] == "application/pdf"


def test_manual_entry_through_formset(client_for):
    c = client_for("accountant")
    cash, rent = Account.objects.get(system_key="CASH"), Account.objects.get(code="5204")
    base = {
        "date": TODAY.isoformat(),
        "description": "Petty cash",
        "reference": "",
        "fs0-TOTAL_FORMS": "2",
        "fs0-INITIAL_FORMS": "0",
        "fs0-MIN_NUM_FORMS": "0",
        "fs0-MAX_NUM_FORMS": "1000",
        "fs0-0-account": rent.pk,
        "fs0-0-debit": "50",
        "fs0-0-credit": "",
        "fs0-1-account": cash.pk,
        "fs0-1-debit": "",
        "fs0-1-credit": "40",
    }
    c.post(reverse("finance:journal_create"), base)
    assert not JournalEntry.objects.exists()  # unbalanced
    c.post(reverse("finance:journal_create"), base | {"fs0-1-credit": "50"})
    entry = JournalEntry.objects.get()
    assert entry.status == "draft" and entry.kind == "manual"
    c.post(reverse("finance:journal_post", args=[entry.pk]))
    entry.refresh_from_db()
    assert entry.status == "posted" and bal("CASH") == D("-50")
    c.post(reverse("finance:journal_reverse", args=[entry.pk]), {"reason": "Wrong account"})
    assert bal("CASH") == 0


def test_failed_auto_posting_notifies_finance(branch, admin_user, make_user, django_capture_on_commit_callbacks):
    from apps.notifications.models import InAppNotification

    accountant = make_user("accountant")
    inv = _invoice(branch)
    Account.objects.filter(system_key="AR_PATIENTS").update(is_active=False)
    with django_capture_on_commit_callbacks(execute=True):
        billing.issue_invoice(inv, admin_user)
    inv.refresh_from_db()
    assert inv.status == "issued"  # the clinic flow is never blocked
    assert InAppNotification.objects.filter(user=accountant).exists()
