from django.db import transaction
from django.utils import timezone

DEFAULT_PREFIXES = {
    "patient": "MRN",
    "appointment": "APT",
    "visit": "VIS",
    "prescription": "RX",
    "lab_order": "LAB",
    "rad_order": "RAD",
    "invoice": "INV",
    "payment": "RCPT",
    "refund": "RFD",
    "claim": "CLM",
    "preauth": "PA",
    "dispense": "DSP",
    "pharmacy_return": "PRT",
    "purchase_request": "PR",
    "purchase_order": "PO",
    "grn": "GRN",
    "supplier_invoice": "SINV",
    "supplier_payment": "SPAY",
    "transfer": "TRF",
    "stock_count": "CNT",
    "journal": "JV",
    "voucher": "VCH",
    "payroll": "PAY",
    "employee": "EMP",
    "asset": "AST",
    "ticket": "MT",
    "leave": "LV",
    "shift": "SH",
}


def next_number(doc_type, branch=None, when=None):
    """Allocate the next document number; locks the sequence row so numbers never repeat."""
    from .models import NumberSequence

    when = when or timezone.localdate()
    with transaction.atomic():
        seq, _ = NumberSequence.objects.select_for_update().get_or_create(
            doc_type=doc_type, defaults={"prefix": DEFAULT_PREFIXES.get(doc_type, doc_type[:3].upper())}
        )
        if seq.reset_yearly and seq.current_year != when.year:
            seq.current_year = when.year
            seq.last_value = 0
        seq.last_value += 1
        seq.save(update_fields=["current_year", "last_value"])
        return seq.pattern.format(
            prefix=seq.prefix,
            year=when.year,
            month=f"{when.month:02d}",
            branch=getattr(branch, "code", ""),
            seq=str(seq.last_value).zfill(seq.padding),
        )


class NumberedMixin:
    """Fills ``number`` on first save from the sequence named by ``NUMBER_DOC_TYPE``."""

    NUMBER_DOC_TYPE = None

    def save(self, *args, **kwargs):
        if not self.number and self.NUMBER_DOC_TYPE:
            self.number = next_number(self.NUMBER_DOC_TYPE, getattr(self, "branch", None))
        super().save(*args, **kwargs)
