from django.db.models.signals import post_save
from django.dispatch import Signal, receiver

# Billing raises the charge (prescriptions) or the cash sale (OTC); finance posts cost of goods.
dispensed = Signal()  # dispense
returned = Signal()  # pharmacy_return

# Movements the pharmacy does not record itself still reach the controlled-drug register.
_EXTERNAL_KINDS = {
    "receipt": "in",
    "transfer_in": "in",
    "transfer_out": "out",
    "issue": "out",
    "adjustment": "adjustment",
}


@receiver(post_save, sender="inventory.StockMove")
def register_controlled_movement(sender, instance, created, **kwargs):
    if not created or instance.kind not in _EXTERNAL_KINDS or not instance.item.is_controlled:
        return
    from .services import record_controlled

    record_controlled(
        item=instance.item,
        batch=instance.batch,
        kind=_EXTERNAL_KINDS[instance.kind],
        quantity=abs(instance.quantity),
        branch=instance.branch,
        reference=instance.reference,
        user=instance.created_by,
    )
