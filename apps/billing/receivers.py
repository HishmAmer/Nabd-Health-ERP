"""Turns clinical events into charges. Runs after the clinical transaction commits."""

import logging
from decimal import Decimal

from django.db import transaction
from django.dispatch import receiver
from django.urls import reverse
from django.utils.translation import gettext as _

from apps.emr.signals import visit_opened
from apps.laboratory.signals import lab_order_cancelled, lab_order_created
from apps.notifications.services import notify_users_with_perm
from apps.pharmacy.signals import dispensed, returned
from apps.radiology.signals import rad_order_cancelled, rad_order_created

from . import services
from .models import ChargeItem, Invoice

log = logging.getLogger(__name__)


def _warn_issued(invoices, what):
    for inv in invoices:
        notify_users_with_perm(
            "billing.approve_invoice",
            _("Invoice %(number)s needs a correction") % {"number": inv.number},
            _("%(what)s was cancelled after the invoice was issued.") % {"what": what},
            url=reverse("billing:invoice_detail", args=[inv.pk]),
            level="warning",
            branch=inv.branch,
        )


@receiver(visit_opened)
def on_visit_opened(sender, visit, **kwargs):
    services.consultation_charge(visit)


@receiver(lab_order_created)
def on_lab_order(sender, order, items, **kwargs):
    with transaction.atomic():
        for item in items:
            if item.price <= 0:
                continue
            services.raise_charge(
                branch=order.branch,
                patient=order.patient,
                visit=order.visit,
                doctor=order.doctor,
                category="lab",
                code=item.test.code,
                description=item.test.name,
                price=item.price,
                source=("laboratory.laborderitem", item.pk),
                user=order.created_by,
            )


@receiver(lab_order_cancelled)
def on_lab_cancelled(sender, order, items, **kwargs):
    issued = services.cancel_charges_for("laboratory.laborderitem", [i.pk for i in items])
    _warn_issued(issued, order.number)


@receiver(rad_order_created)
def on_rad_order(sender, order, **kwargs):
    if order.price <= 0:
        return
    services.raise_charge(
        branch=order.branch,
        patient=order.patient,
        visit=order.visit,
        doctor=order.doctor,
        category="radiology",
        code=order.exam.code,
        description=order.exam.name,
        price=order.price,
        source=("radiology.radorder", order.pk),
        user=order.created_by,
    )


@receiver(rad_order_cancelled)
def on_rad_cancelled(sender, order, **kwargs):
    _warn_issued(services.cancel_charges_for("radiology.radorder", [order.pk]), order.number)


@receiver(dispensed)
def on_dispensed(sender, dispense, **kwargs):
    lines = list(dispense.lines.select_related("item"))
    with transaction.atomic():
        invoice = None
        if dispense.kind == "otc":
            # Counter sales get their own invoice, paid at once, never mixed into the visit bill.
            invoice = Invoice.objects.create(
                branch=dispense.branch,
                patient=dispense.patient,
                customer_name=dispense.customer_name,
                kind="cash",
                notes=dispense.number,
                created_by=dispense.created_by,
            )
        visit = dispense.prescription.visit if dispense.prescription_id else None
        doctor = dispense.prescription.doctor if dispense.prescription_id else None
        for line in lines:
            services.raise_charge(
                branch=dispense.branch,
                patient=dispense.patient,
                visit=visit,
                doctor=doctor,
                category="pharmacy",
                code=line.item.sku,
                description=str(line.item),
                price=line.unit_price,
                quantity=line.quantity,
                vat_applicable=line.vat_rate > 0,
                source=("pharmacy.dispenseline", line.pk),
                invoice=invoice,
                user=dispense.created_by,
            )
        if invoice is not None:
            services.issue_invoice(invoice, dispense.created_by)


@receiver(returned)
def on_returned(sender, pharmacy_return, **kwargs):
    ret = pharmacy_return
    refund_for = {}
    with transaction.atomic():
        for rl in ret.lines.select_related("dispense_line"):
            charge = (
                ChargeItem.objects.filter(source_type="pharmacy.dispenseline", source_id=rl.dispense_line_id)
                .select_related("invoice")
                .first()
            )
            if charge is None or charge.status == "cancelled":
                continue
            inv = charge.invoice
            if inv is None or inv.is_editable:
                charge.quantity -= rl.quantity
                if charge.quantity <= 0:
                    charge.quantity, charge.status, charge.invoice = Decimal("0"), "cancelled", None
                charge.save(update_fields=["quantity", "status", "invoice", "updated_at"])
                if inv is not None:
                    services.recalc_invoice(inv)
            elif inv.status != "cancelled":
                share = charge.patient_amount * rl.quantity / charge.quantity if charge.quantity else 0
                refund_for[inv] = refund_for.get(inv, Decimal("0")) + services.money(share)
        for inv, amount in refund_for.items():
            room = inv.refundable - services.pending_refunds(inv)
            amount = min(amount, room)
            if amount > 0:
                services.request_refund(inv, ret.created_by, amount, _("Pharmacy return %(n)s") % {"n": ret.number})
            else:
                log.info("Return %s on unpaid invoice %s; nothing to refund", ret.number, inv.number)
                _warn_issued([inv], ret.number)
