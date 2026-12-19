from django import forms
from django.forms import inlineformset_factory
from django.utils.translation import gettext_lazy as _

from apps.core.forms import StyledForm, StyledModelForm
from apps.inventory.forms import LineForm

from .models import Account, CostCenter, JournalEntry, JournalLine, Voucher

CASH_KEYS = ["CASH", "BANK", "CARD", "WALLET"]


def postable():
    return Account.objects.filter(is_postable=True, is_active=True).order_by("code")


class AccountForm(StyledModelForm):
    class Meta:
        model = Account
        fields = ["code", "name_ar", "name_en", "type", "parent", "is_postable", "system_key", "is_active"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["parent"].queryset = Account.objects.filter(is_postable=False).order_by("code")

    def clean(self):
        data = super().clean()
        parent, code = data.get("parent"), data.get("code") or ""
        if parent and not code.startswith(parent.code):
            self.add_error("code", _("The code must start with the parent's code %(c)s.") % {"c": parent.code})
        if parent and data.get("type") and parent.type != data["type"]:
            self.add_error("type", _("Use the same type as the parent account."))
        if self.instance.pk and data.get("is_postable") is False and self.instance.lines.exists():
            self.add_error("is_postable", _("This account already has entries."))
        return data


class CostCenterForm(StyledModelForm):
    class Meta:
        model = CostCenter
        fields = ["code", "name_ar", "name_en", "branch", "clinic", "is_active"]


class JournalEntryForm(StyledModelForm):
    class Meta:
        model = JournalEntry
        fields = ["date", "description", "reference"]


class JournalLineForm(LineForm):
    class Meta:
        model = JournalLine
        fields = ["account", "cost_center", "description", "debit", "credit"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["account"].queryset = postable()
        self.fields["cost_center"].queryset = CostCenter.objects.filter(is_active=True)
        for name in ("debit", "credit"):
            self.fields[name].required = False

    def clean(self):
        data = super().clean()
        for name in ("debit", "credit"):
            data[name] = data.get(name) or 0
        if data.get("debit") and data.get("credit"):
            raise forms.ValidationError(_("Enter a debit or a credit, not both."))
        return data


class BaseLineFormSet(forms.BaseInlineFormSet):
    def clean(self):
        super().clean()
        debit = credit = 0
        rows = 0
        for f in self.forms:
            if not f.cleaned_data or f.cleaned_data.get("DELETE"):
                continue
            debit += f.cleaned_data.get("debit") or 0
            credit += f.cleaned_data.get("credit") or 0
            rows += 1
        if rows < 2:
            raise forms.ValidationError(_("An entry needs at least two lines."))
        if debit != credit:
            raise forms.ValidationError(
                _("Debits (%(d)s) and credits (%(c)s) must be equal.") % {"d": debit, "c": credit}
            )


JournalLineFormSet = inlineformset_factory(
    JournalEntry, JournalLine, form=JournalLineForm, formset=BaseLineFormSet, extra=4, can_delete=True
)


class VoucherForm(StyledModelForm):
    class Meta:
        model = Voucher
        fields = [
            "kind",
            "date",
            "party",
            "amount",
            "cash_account",
            "counter_account",
            "cost_center",
            "reference",
            "description",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["cash_account"].queryset = postable().filter(system_key__in=CASH_KEYS)
        self.fields["counter_account"].queryset = postable().exclude(system_key__in=CASH_KEYS)
        self.fields["cost_center"].queryset = CostCenter.objects.filter(is_active=True)

    def clean_amount(self):
        amount = self.cleaned_data["amount"]
        if amount <= 0:
            raise forms.ValidationError(_("Enter an amount."))
        return amount


class ReverseForm(StyledForm):
    reason = forms.CharField(label=_("Reason"), max_length=200)
