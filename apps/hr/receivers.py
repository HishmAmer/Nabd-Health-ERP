"""Doctor commissions follow the money: they accrue when an invoice is settled and shrink with refunds."""

from django.dispatch import receiver

from apps.billing import signals as billing

from . import services


@receiver(billing.payment_received)
def payment_received(sender, payment, **kwargs):
    services.accrue_commissions(payment.invoice)


@receiver(billing.refund_paid)
def refund_paid(sender, refund, **kwargs):
    services.reverse_commissions_for_refund(refund)
