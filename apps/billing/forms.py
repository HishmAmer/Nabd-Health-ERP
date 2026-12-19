from django import forms
from django.forms import inlineformset_factory
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.core.forms import StyledForm, StyledModelForm
from apps.inventory.forms import LineForm

from .models import (
    CATEGORIES,
    PAYMENT_METHODS,
    InsuranceCompany,
    InsurancePlan,
    PatientInsurance,
    PreAuthorization,
    PriceList,
    ServiceItem,
    ServicePriceItem,
)


class ServiceItemForm(StyledModelForm):
    class Meta:
        model = ServiceItem
        fields = ["code", "category", "name_ar", "name_en", "price", "vat_applicable", "is_active"]


class PriceListForm(StyledModelForm):
    class Meta:
        model = PriceList
        fields = ["name_ar", "name_en", "is_default", "valid_from", "valid_to", "is_active"]

    def clean_is_default(self):
        value = self.cleaned_data["is_default"]
        if value and PriceList.objects.filter(is_default=True).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError(_("Another price list is already the default."))
        return value


class PriceEntryForm(LineForm):
    class Meta:
        model = ServicePriceItem
        fields = ["kind", "code", "price"]


PriceEntryFormSet = inlineformset_factory(PriceList, ServicePriceItem, form=PriceEntryForm, extra=5, can_delete=True)


class InsuranceCompanyForm(StyledModelForm):
    class Meta:
        model = InsuranceCompany
        fields = [
            "code",
            "name_ar",
            "name_en",
            "payer_id",
            "vat_number",
            "price_list",
            "phone",
            "email",
            "payment_terms_days",
            "is_active",
        ]


class InsurancePlanForm(StyledModelForm):
    excluded_categories = forms.MultipleChoiceField(
        label=_("Not covered"), choices=CATEGORIES, required=False, widget=forms.CheckboxSelectMultiple
    )

    class Meta:
        model = InsurancePlan
        fields = [
            "company",
            "name",
            "coinsurance_percent",
            "max_patient_share",
            "annual_limit",
            "preauth_above",
            "excluded_categories",
            "is_active",
        ]

    def clean_coinsurance_percent(self):
        value = self.cleaned_data["coinsurance_percent"]
        if not 0 <= value <= 100:
            raise forms.ValidationError(_("Enter a percentage between 0 and 100."))
        return value


class PatientInsuranceForm(StyledModelForm):
    class Meta:
        model = PatientInsurance
        fields = ["patient", "plan", "member_no", "policy_no", "valid_from", "valid_to", "is_primary"]

    def clean(self):
        data = super().clean()
        if data.get("valid_from") and data.get("valid_to") and data["valid_to"] < data["valid_from"]:
            self.add_error("valid_to", _("The end date is before the start date."))
        return data


class PreAuthForm(StyledModelForm):
    class Meta:
        model = PreAuthorization
        fields = ["patient", "policy", "visit", "services", "diagnosis", "requested_amount", "notes"]
        widgets = {"services": forms.Textarea(attrs={"rows": 3})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        patient = self.initial.get("patient") or self.data.get("patient")
        today = timezone.localdate()
        qs = PatientInsurance.objects.filter(valid_to__gte=today).select_related("plan__company")
        self.fields["policy"].queryset = qs.filter(patient_id=patient) if patient else qs
        self.fields["visit"].required = False

    def clean(self):
        data = super().clean()
        if data.get("policy") and data.get("patient") and data["policy"].patient_id != data["patient"].pk:
            self.add_error("policy", _("This insurance belongs to another patient."))
        return data


class PreAuthDecisionForm(StyledForm):
    approved_amount = forms.DecimalField(
        label=_("Approved amount"), min_value=0, decimal_places=2, help_text=_("0 means rejected.")
    )
    approval_no = forms.CharField(label=_("Approval number"), max_length=40, required=False)
    valid_until = forms.DateField(label=_("Valid until"), required=False)
    notes = forms.CharField(label=_("Notes"), max_length=255, required=False)


class AddServiceForm(StyledForm):
    service = forms.ModelChoiceField(label=_("Service"), queryset=ServiceItem.objects.filter(is_active=True))
    quantity = forms.DecimalField(label=_("Qty"), min_value=0.001, decimal_places=3, initial=1)


class DiscountForm(StyledForm):
    amount = forms.DecimalField(label=_("Discount amount"), min_value=0, decimal_places=2)
    reason = forms.CharField(label=_("Reason"), max_length=255, required=False)


class CancelForm(StyledForm):
    reason = forms.CharField(label=_("Reason"), max_length=255)


class RefundRequestForm(StyledForm):
    amount = forms.DecimalField(label=_("Amount"), min_value=0.01, decimal_places=2)
    method = forms.ChoiceField(label=_("Method"), choices=PAYMENT_METHODS)
    reason = forms.CharField(label=_("Reason"), max_length=255)


class OpenShiftForm(StyledForm):
    opening_float = forms.DecimalField(label=_("Opening cash float"), min_value=0, decimal_places=2, initial=0)


class CloseShiftForm(StyledForm):
    counted_cash = forms.DecimalField(label=_("Counted cash"), min_value=0, decimal_places=2)
    notes = forms.CharField(label=_("Notes"), max_length=255, required=False)


class BuildClaimForm(StyledForm):
    company = forms.ModelChoiceField(
        label=_("Insurance company"), queryset=InsuranceCompany.objects.filter(is_active=True)
    )
    date_from = forms.DateField(label=_("From"))
    date_to = forms.DateField(label=_("To"))

    def clean(self):
        data = super().clean()
        if data.get("date_from") and data.get("date_to") and data["date_to"] < data["date_from"]:
            self.add_error("date_to", _("The end date is before the start date."))
        return data


class ClaimPaymentForm(StyledForm):
    amount = forms.DecimalField(label=_("Amount received"), min_value=0.01, decimal_places=2)
    reference = forms.CharField(label=_("Reference"), max_length=60, required=False)
