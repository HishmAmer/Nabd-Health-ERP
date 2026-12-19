from django import forms
from django.utils.translation import gettext_lazy as _

from .branching import default_branch


class StyledFormMixin:
    """Applies the design-system classes and scopes foreign keys to the working branch."""

    def _style(self):
        for _name, field in self.fields.items():
            widget = field.widget
            if isinstance(widget, forms.HiddenInput):
                continue
            if isinstance(field, forms.DateTimeField) and isinstance(widget, forms.DateTimeInput):
                field.widget = widget = forms.DateTimeInput(attrs=widget.attrs, format="%Y-%m-%dT%H:%M")
                widget.input_type = "datetime-local"
            elif isinstance(field, forms.DateField) and isinstance(widget, forms.DateInput):
                field.widget = widget = forms.DateInput(attrs=widget.attrs, format="%Y-%m-%d")
                widget.input_type = "date"
            elif isinstance(field, forms.TimeField) and isinstance(widget, forms.TimeInput):
                field.widget = widget = forms.TimeInput(attrs=widget.attrs, format="%H:%M")
                widget.input_type = "time"
            if isinstance(widget, (forms.CheckboxInput,)):
                css = "checkbox"
            elif isinstance(widget, (forms.CheckboxSelectMultiple, forms.RadioSelect)):
                css = "choice-list"
            elif isinstance(widget, (forms.Select, forms.SelectMultiple)):
                css = "select"
            elif isinstance(widget, forms.Textarea):
                css = "textarea"
                widget.attrs.setdefault("rows", 3)
            elif isinstance(widget, forms.ClearableFileInput):
                css = "file-input"
            else:
                css = "input"
            widget.attrs["class"] = (widget.attrs.get("class", "") + " " + css).strip()
            if field.required:
                widget.attrs["required"] = True
            if isinstance(field, forms.DecimalField):
                widget.attrs.setdefault("dir", "ltr")
                widget.attrs.setdefault("inputmode", "decimal")

    def _scope_branch(self, request):
        branch = getattr(request, "branch", None)
        for _name, field in self.fields.items():
            qs = getattr(field, "queryset", None)
            if qs is None:
                continue
            model = qs.model
            if branch is not None and any(f.name == "branch" for f in model._meta.fields):
                field.queryset = qs.filter(branch=branch)


class StyledForm(StyledFormMixin, forms.Form):
    def __init__(self, *args, request=None, **kwargs):
        self.request = request
        super().__init__(*args, **kwargs)
        if request is not None:
            self._scope_branch(request)
        self._style()


class StyledModelForm(StyledFormMixin, forms.ModelForm):
    def __init__(self, *args, request=None, **kwargs):
        self.request = request
        super().__init__(*args, **kwargs)
        if request is not None:
            self._scope_branch(request)
            if "branch" in self.fields and not getattr(self, "keep_branch_field", False):
                if getattr(request, "branch", None) is not None or not self.instance._state.adding:
                    del self.fields["branch"]
        self._style()

    def save(self, commit=True):
        obj = super().save(commit=False)
        if self.request is not None and hasattr(obj, "branch_id") and not obj.branch_id:
            obj.branch = default_branch(self.request)
        if commit:
            obj.save()
            self.save_m2m()
        return obj


class DateRangeForm(StyledForm):
    date_from = forms.DateField(label=_("From"), required=False)
    date_to = forms.DateField(label=_("To"), required=False)
