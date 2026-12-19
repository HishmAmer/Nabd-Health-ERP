from django.dispatch import Signal

# Billing listens to these to add and void charges; sent with ``order`` and ``items``.
lab_order_created = Signal()
lab_order_cancelled = Signal()
lab_order_verified = Signal()
