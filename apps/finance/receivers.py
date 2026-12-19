"""Automatic journal entries. They run after the source transaction commits, so a posting problem never blocks
the clinic; it is logged and the accountants are told so they can post it by hand."""

import functools
import logging

from django.core.exceptions import ValidationError
from django.db import transaction
from django.dispatch import receiver
from django.urls import reverse
from django.utils.translation import gettext as _

from apps.billing import signals as billing
from apps.inventory import signals as inventory
from apps.notifications.services import notify_users_with_perm
from apps.pharmacy import signals as pharmacy

from . import services

log = logging.getLogger(__name__)


def safe_posting(fn):
    @functools.wraps(fn)
    def wrapper(sender, **kwargs):
        try:
            with transaction.atomic():
                return fn(sender, **kwargs)
        except ValidationError as exc:
            doc = next((v for k, v in kwargs.items() if k != "signal"), None)
            log.warning("Automatic posting failed for %s: %s", doc, exc.messages)
            notify_users_with_perm(
                "finance.approve_journalentry",
                _("Entry not posted for %(doc)s") % {"doc": doc},
                exc.messages[0],
                url=reverse("finance:home"),
                level="warning",
                branch=getattr(doc, "branch", None),
            )
            return None

    return wrapper


@receiver(billing.invoice_issued)
@safe_posting
def invoice_issued(sender, invoice, **kwargs):
    services.post_invoice(invoice)


@receiver(billing.invoice_cancelled)
@safe_posting
def invoice_cancelled(sender, invoice, **kwargs):
    services.reverse_source("billing.invoice", invoice.pk, reason=invoice.cancel_reason)


@receiver(billing.payment_received)
@safe_posting
def payment_received(sender, payment, **kwargs):
    services.post_payment(payment)


@receiver(billing.refund_paid)
@safe_posting
def refund_paid(sender, refund, **kwargs):
    services.post_refund(refund)


@receiver(billing.shift_closed)
@safe_posting
def shift_closed(sender, shift, **kwargs):
    services.post_shift_difference(shift)


@receiver(billing.claim_responded)
@safe_posting
def claim_responded(sender, claim, **kwargs):
    services.post_claim_response(claim)


@receiver(billing.claim_paid)
@safe_posting
def claim_paid(sender, claim, amount, **kwargs):
    services.post_claim_payment(claim, amount)


@receiver(inventory.goods_received)
@safe_posting
def goods_received(sender, receipt, **kwargs):
    services.post_goods_received(receipt)


@receiver(inventory.supplier_invoice_posted)
@safe_posting
def supplier_invoice(sender, invoice, **kwargs):
    services.post_supplier_invoice(invoice)


@receiver(inventory.supplier_paid)
@safe_posting
def supplier_paid(sender, payment, **kwargs):
    services.post_supplier_payment(payment)


@receiver(inventory.stock_adjusted)
@safe_posting
def stock_adjusted(sender, count, **kwargs):
    services.post_stock_adjustment(count)


@receiver(pharmacy.dispensed)
@safe_posting
def dispensed(sender, dispense, **kwargs):
    services.post_dispense_cost(dispense)


@receiver(pharmacy.returned)
@safe_posting
def returned(sender, pharmacy_return, **kwargs):
    services.post_return_cost(pharmacy_return)
