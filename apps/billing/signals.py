"""Billing events; finance posts journal entries from these, HR reads them for commissions."""

from django.dispatch import Signal

invoice_issued = Signal()  # invoice
invoice_cancelled = Signal()  # invoice
payment_received = Signal()  # payment
refund_paid = Signal()  # refund
shift_closed = Signal()  # shift
claim_submitted = Signal()  # claim
claim_responded = Signal()  # claim
claim_paid = Signal()  # claim, amount
