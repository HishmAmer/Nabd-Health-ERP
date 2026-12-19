from django.dispatch import Signal

# Billing listens to these; sent with ``order``.
rad_order_created = Signal()
rad_order_cancelled = Signal()
