from django import forms
from django.forms import inlineformset_factory
from django.utils.translation import gettext_lazy as _

from apps.core.forms import StyledForm, StyledModelForm

from .models import (
    Item,
    PurchaseOrder,
    PurchaseOrderLine,
    PurchaseRequest,
    PurchaseRequestLine,
    StockTransfer,
    StockTransferLine,
    Supplier,
    SupplierInvoice,
    SupplierPayment,
    Warehouse,
)


class ItemForm(StyledModelForm):
    class Meta:
        model = Item
        fields = [
            "sku",
            "barcode",
            "name_ar",
            "name_en",
            "category",
            "kind",
            "is_drug",
            "generic_name",
            "strength",
            "dosage_form",
            "allergy_class",
            "is_controlled",
            "otc_allowed",
            "unit",
            "purchase_unit",
            "purchase_factor",
            "reorder_level",
            "sale_price",
            "vat_applicable",
            "is_active",
        ]

    def clean(self):
        data = super().clean()
        if data.get("is_controlled") and data.get("otc_allowed"):
            self.add_error("otc_allowed", _("Controlled drugs cannot be sold without a prescription."))
        if data.get("is_drug") and not data.get("generic_name"):
            self.add_error("generic_name", _("Needed for interaction and allergy checks."))
        return data


class LineForm(StyledModelForm):
    """Compact widgets for table rows."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for f in self.fields.values():
            f.widget.attrs["class"] = f.widget.attrs.get("class", "") + " h-8"
        if "item" in self.fields:
            self.fields["item"].queryset = Item.objects.filter(is_active=True).only("name_ar", "name_en", "strength")


class PRLineForm(LineForm):
    class Meta:
        model = PurchaseRequestLine
        fields = ["item", "quantity", "notes"]


class POLineForm(LineForm):
    class Meta:
        model = PurchaseOrderLine
        fields = ["item", "quantity", "factor", "unit_price", "vat_rate"]


class TransferLineForm(LineForm):
    class Meta:
        model = StockTransferLine
        fields = ["item", "quantity"]


PRLineFormSet = inlineformset_factory(PurchaseRequest, PurchaseRequestLine, form=PRLineForm, extra=3, can_delete=True)
POLineFormSet = inlineformset_factory(PurchaseOrder, PurchaseOrderLine, form=POLineForm, extra=3, can_delete=True)
TransferLineFormSet = inlineformset_factory(
    StockTransfer, StockTransferLine, form=TransferLineForm, extra=3, can_delete=True
)


class PurchaseRequestForm(StyledModelForm):
    class Meta:
        model = PurchaseRequest
        fields = ["warehouse", "needed_by", "notes"]
        widgets = {"notes": forms.Textarea(attrs={"rows": 2})}


class PurchaseOrderForm(StyledModelForm):
    class Meta:
        model = PurchaseOrder
        fields = ["supplier", "warehouse", "order_date", "expected_date", "notes"]
        widgets = {"notes": forms.Textarea(attrs={"rows": 2})}


class TransferForm(StyledModelForm):
    class Meta:
        model = StockTransfer
        fields = ["source", "destination", "notes"]

    def clean(self):
        data = super().clean()
        if data.get("source") and data.get("source") == data.get("destination"):
            self.add_error("destination", _("Choose a different warehouse."))
        return data


class WarehouseForm(StyledModelForm):
    keep_branch_field = True

    class Meta:
        model = Warehouse
        fields = ["branch", "code", "name_ar", "name_en", "kind", "is_active"]


class SupplierForm(StyledModelForm):
    class Meta:
        model = Supplier
        fields = [
            "code",
            "name",
            "vat_number",
            "contact_person",
            "phone",
            "email",
            "address",
            "payment_terms_days",
            "is_active",
        ]


class SupplierInvoiceForm(StyledModelForm):
    class Meta:
        model = SupplierInvoice
        fields = ["supplier", "supplier_invoice_no", "invoice_date", "due_date", "subtotal", "vat_amount"]

    def save(self, commit=True):
        obj = super().save(commit=False)
        obj.total = (obj.subtotal or 0) + (obj.vat_amount or 0)
        if commit:
            obj.save()
        return obj


class SupplierPaymentForm(StyledModelForm):
    class Meta:
        model = SupplierPayment
        fields = ["supplier", "invoice", "amount", "method", "payment_date", "reference"]


class OrderFromRequestForm(StyledForm):
    supplier = forms.ModelChoiceField(label=_("Supplier"), queryset=Supplier.objects.filter(is_active=True))


class InvoiceFromReceiptForm(StyledForm):
    supplier_invoice_no = forms.CharField(label=_("Supplier invoice no."), max_length=60)
    invoice_date = forms.DateField(label=_("Invoice date"), required=False)


class PayForm(StyledForm):
    amount = forms.DecimalField(label=_("Amount"), min_value=0.01, decimal_places=2)
    method = forms.ChoiceField(label=_("Method"), choices=SupplierPayment.METHODS)
    reference = forms.CharField(label=_("Reference"), required=False, max_length=60)


class StartCountForm(StyledForm):
    warehouse = forms.ModelChoiceField(label=_("Warehouse"), queryset=Warehouse.objects.filter(is_active=True))
    notes = forms.CharField(label=_("Notes"), required=False, max_length=255)
