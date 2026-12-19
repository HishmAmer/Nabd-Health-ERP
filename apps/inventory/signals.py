from django.dispatch import Signal

# Finance subscribes to these to post journal entries.
goods_received = Signal()  # receipt
supplier_invoice_posted = Signal()  # invoice
supplier_paid = Signal()  # payment
stock_adjusted = Signal()  # count
