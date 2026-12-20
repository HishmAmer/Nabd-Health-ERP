import datetime

from django import forms
from django.core.exceptions import ValidationError
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.core.forms import StyledForm, StyledModelForm

from .models import Asset, MaintenanceTicket


class AssetForm(StyledModelForm):
    class Meta:
        model = Asset
        fields = [
            "branch",
            "name_ar",
            "name_en",
            "category",
            "clinic",
            "custodian",
            "serial_no",
            "manufacturer",
            "model_name",
            "supplier",
            "purchase_date",
            "in_service_date",
            "cost",
            "salvage_value",
            "useful_life_months",
            "warranty_until",
            "maintenance_interval_days",
            "last_maintenance",
            "notes",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["useful_life_months"].required = False
        self.fields["useful_life_months"].help_text = _("Leave empty to use the category default.")
        self.fields["maintenance_interval_days"].required = False
        if self.instance.pk and self.instance.depreciation.exists():
            # Changing these after charging depreciation would rewrite history; dispose and re-register instead.
            for name in ("cost", "salvage_value", "useful_life_months", "in_service_date"):
                self.fields[name].disabled = True

    def clean(self):
        data = super().clean()
        cost, salvage = data.get("cost"), data.get("salvage_value") or 0
        if cost is not None and cost <= 0:
            self.add_error("cost", _("Enter the purchase cost."))
        if cost is not None and salvage > cost:
            self.add_error("salvage_value", _("The salvage value is more than the cost."))
        if (
            data.get("in_service_date")
            and data.get("purchase_date")
            and data["in_service_date"] < data["purchase_date"]
        ):
            self.add_error("in_service_date", _("An asset cannot enter service before it is bought."))
        data["maintenance_interval_days"] = data.get("maintenance_interval_days") or 0
        data["useful_life_months"] = data.get("useful_life_months") or 0
        return data


class TicketForm(StyledModelForm):
    class Meta:
        model = MaintenanceTicket
        fields = [
            "asset",
            "kind",
            "priority",
            "description",
            "takes_out_of_service",
            "scheduled_for",
            "assigned_to",
            "vendor",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["asset"].queryset = self.fields["asset"].queryset.exclude(status="disposed")


class CompleteTicketForm(StyledForm):
    resolution = forms.CharField(label=_("Work done"), widget=forms.Textarea)
    cost = forms.DecimalField(label=_("Cost"), min_value=0, required=False, max_digits=12, decimal_places=2)
    paid_from = forms.ChoiceField(label=_("Paid from"), choices=MaintenanceTicket.PAID_FROM, required=False)

    def clean(self):
        data = super().clean()
        if data.get("cost") and not data.get("paid_from"):
            self.add_error("paid_from", _("Choose how the cost was paid."))
        return data


class CapitalizeForm(StyledForm):
    paid_from = forms.ChoiceField(
        label=_("Paid from"), choices=[("AP", _("Supplier account")), ("BANK", _("Bank")), ("CASH", _("Cash"))]
    )


class DisposeForm(StyledForm):
    date = forms.DateField(label=_("Date"), initial=timezone.localdate)
    proceeds = forms.DecimalField(label=_("Sale proceeds"), min_value=0, initial=0, max_digits=12, decimal_places=2)
    received_in = forms.ChoiceField(label=_("Received in"), choices=[("CASH", _("Cash")), ("BANK", _("Bank"))])
    reason = forms.CharField(label=_("Reason"), max_length=255)

    def clean_date(self):
        d = self.cleaned_data["date"]
        if d > timezone.localdate():
            raise ValidationError(_("The date is in the future."))
        return d


class DepreciationRunForm(StyledForm):
    year = forms.IntegerField(label=_("Year"), min_value=2000, max_value=2100)
    month = forms.TypedChoiceField(label=_("Month"), coerce=int, choices=[(m, f"{m:02d}") for m in range(1, 13)])

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        last = timezone.localdate().replace(day=1) - datetime.timedelta(days=1)
        self.fields["year"].initial, self.fields["month"].initial = last.year, last.month
