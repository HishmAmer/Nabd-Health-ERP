from django.dispatch import Signal

# Sent once a visit starts; billing subscribes to raise the consultation charge.
visit_opened = Signal()
visit_signed = Signal()
