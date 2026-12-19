from decimal import Decimal

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Sum
from django.utils.translation import gettext as _

from apps.inventory.models import StockBatch, Warehouse
from apps.inventory.services import issue_stock, money, return_to_batch

from . import signals
from .models import ControlledDrugEntry, Dispense, DispenseLine, PharmacyReturn, PharmacyReturnLine

ZERO = Decimal("0")
VAT_RATE = Decimal("15")


def pharmacy_warehouse(branch):
    wh = Warehouse.objects.filter(branch=branch, kind="pharmacy", is_active=True).order_by("pk").first()
    if wh is None:
        raise ValidationError(_("No pharmacy store is set up for this branch."))
    return wh


def controlled_balance(item, branch):
    return StockBatch.objects.filter(item=item, warehouse__branch=branch).aggregate(q=Sum("quantity"))["q"] or ZERO


def record_controlled(
    *, item, batch, kind, quantity, branch, reference, user=None, patient=None, prescriber=None, witness=None
):
    return ControlledDrugEntry.objects.create(
        branch=branch,
        item=item,
        batch=batch,
        kind=kind,
        quantity=quantity,
        balance_after=controlled_balance(item, branch),
        patient=patient,
        prescriber=prescriber,
        reference=reference,
        created_by=user,
        witness=witness,
    )


def _issue_lines(dispense, item, quantity, user, prescription_item=None):
    moves = issue_stock(
        item=item,
        warehouse=dispense.warehouse,
        quantity=quantity,
        kind="dispense",
        reference=dispense.number,
        user=user,
    )
    vat = VAT_RATE if item.vat_applicable else ZERO
    lines = []
    for m in moves:
        line = DispenseLine.objects.create(
            dispense=dispense,
            item=item,
            batch=m.batch,
            prescription_item=prescription_item,
            quantity=-m.quantity,
            unit_price=item.sale_price,
            unit_cost=m.unit_cost,
            vat_rate=vat,
        )
        lines.append(line)
        if item.is_controlled:
            record_controlled(
                item=item,
                batch=m.batch,
                kind="out",
                quantity=-m.quantity,
                branch=dispense.branch,
                reference=dispense.number,
                user=user,
                patient=dispense.patient,
                prescriber=dispense.prescription.doctor if dispense.prescription else None,
                witness=dispense.witness,
            )
    return lines


def _totals(dispense):
    subtotal = vat = ZERO
    for line in dispense.lines.all():
        subtotal += line.line_total
        vat += line.line_total * line.vat_rate / 100
    dispense.subtotal, dispense.vat_amount = money(subtotal), money(vat)
    dispense.total = dispense.subtotal + dispense.vat_amount
    dispense.save(update_fields=["subtotal", "vat_amount", "total", "updated_at"])


@transaction.atomic
def dispense_prescription(rx, user, quantities, warehouse=None, witness=None, notes=""):
    """``quantities`` maps prescription item id to the quantity handed out now (partial fills allowed)."""
    from apps.emr.models import Prescription

    rx = Prescription.objects.select_for_update().get(pk=rx.pk)
    if rx.status not in ("active", "partially_dispensed"):
        raise ValidationError(
            _("This prescription cannot be dispensed (%(status)s).") % {"status": rx.get_status_display()}
        )
    items = {i.pk: i for i in rx.items.select_related("item")}
    wanted = {pk: Decimal(str(q)) for pk, q in quantities.items() if q not in (None, "") and Decimal(str(q)) > 0}
    if not wanted:
        raise ValidationError(_("Enter a quantity for at least one drug."))
    for pk, qty in wanted.items():
        pi = items.get(int(pk))
        if pi is None:
            raise ValidationError(_("Unknown prescription line."))
        if qty > pi.remaining_quantity:
            raise ValidationError(
                _("%(drug)s: only %(left)s left on this prescription.")
                % {"drug": pi.item, "left": f"{pi.remaining_quantity.normalize():f}"}
            )
        if pi.item.is_controlled and witness is None:
            raise ValidationError(_("%(drug)s is a controlled drug: a witness is required.") % {"drug": pi.item})
    if witness is not None and witness.pk == user.pk:
        raise ValidationError(_("The witness must be another staff member."))
    dispense = Dispense.objects.create(
        created_by=user,
        branch=rx.branch,
        kind="prescription",
        prescription=rx,
        patient=rx.patient,
        warehouse=warehouse or pharmacy_warehouse(rx.branch),
        witness=witness,
        notes=notes,
    )
    for pk, qty in wanted.items():
        pi = items[int(pk)]
        _issue_lines(dispense, pi.item, qty, user, prescription_item=pi)
        pi.dispensed_quantity += qty
        pi.save(update_fields=["dispensed_quantity"])
    rx.status = "dispensed" if all(i.remaining_quantity <= 0 for i in items.values()) else "partially_dispensed"
    rx.save(update_fields=["status", "updated_at"])
    _totals(dispense)
    transaction.on_commit(lambda: signals.dispensed.send(Dispense, dispense=dispense))
    return dispense


@transaction.atomic
def sell_otc(user, lines, branch, patient=None, customer_name="", warehouse=None):
    """``lines``: (item, quantity) pairs. Only items marked for sale without prescription, never controlled."""
    lines = [(item, Decimal(str(q))) for item, q in lines if q and Decimal(str(q)) > 0]
    if not lines:
        raise ValidationError(_("Add at least one item."))
    for item, _q in lines:
        if not item.otc_allowed or item.is_controlled:
            raise ValidationError(_("%(item)s needs a prescription.") % {"item": item})
    dispense = Dispense.objects.create(
        created_by=user,
        branch=branch,
        kind="otc",
        patient=patient,
        customer_name=customer_name,
        warehouse=warehouse or pharmacy_warehouse(branch),
    )
    for item, qty in lines:
        _issue_lines(dispense, item, qty, user)
    _totals(dispense)
    transaction.on_commit(lambda: signals.dispensed.send(Dispense, dispense=dispense))
    return dispense


@transaction.atomic
def return_items(dispense, user, quantities, reason):
    """``quantities`` maps dispense line id to quantity returned; stock goes back to its batch."""
    if not user.has_perm("pharmacy.add_pharmacyreturn"):
        raise PermissionDenied
    if not (reason or "").strip():
        raise ValidationError(_("Give a reason for the return."))
    lines = {ln.pk: ln for ln in dispense.lines.select_related("item", "batch", "prescription_item")}
    wanted = {int(pk): Decimal(str(q)) for pk, q in quantities.items() if q not in (None, "") and Decimal(str(q)) > 0}
    if not wanted:
        raise ValidationError(_("Enter a quantity to return."))
    ret = PharmacyReturn.objects.create(
        created_by=user, branch=dispense.branch, dispense=dispense, reason=reason.strip()
    )
    total = ZERO
    for pk, qty in wanted.items():
        line = lines.get(pk)
        if line is None or qty > line.returnable:
            raise ValidationError(_("Return quantity is more than what was dispensed."))
        if line.batch.expiry_date and line.batch.days_to_expiry is not None and line.batch.days_to_expiry < 0:
            raise ValidationError(_("%(item)s has expired and cannot go back to stock.") % {"item": line.item})
        return_to_batch(batch=line.batch, quantity=qty, reference=ret.number, user=user)
        line.returned_quantity += qty
        line.save(update_fields=["returned_quantity"])
        PharmacyReturnLine.objects.create(pharmacy_return=ret, dispense_line=line, quantity=qty)
        total += qty * line.unit_price * (1 + line.vat_rate / 100)
        if line.prescription_item_id:
            pi = line.prescription_item
            pi.dispensed_quantity -= qty
            pi.save(update_fields=["dispensed_quantity"])
        if line.item.is_controlled:
            record_controlled(
                item=line.item,
                batch=line.batch,
                kind="return",
                quantity=qty,
                branch=dispense.branch,
                reference=ret.number,
                user=user,
                patient=dispense.patient,
            )
    ret.total = money(total)
    ret.save(update_fields=["total", "updated_at"])
    all_lines = list(dispense.lines.all())
    dispense.status = "returned" if all(ln.returnable <= 0 for ln in all_lines) else "partially_returned"
    dispense.save(update_fields=["status", "updated_at"])
    if dispense.prescription_id:
        rx = dispense.prescription
        items = list(rx.items.all())
        rx.status = (
            "active"
            if all(i.dispensed_quantity <= 0 for i in items)
            else "dispensed" if all(i.remaining_quantity <= 0 for i in items) else "partially_dispensed"
        )
        rx.save(update_fields=["status", "updated_at"])
    transaction.on_commit(lambda: signals.returned.send(PharmacyReturn, pharmacy_return=ret))
    return ret
