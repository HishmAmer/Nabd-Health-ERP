import re

from django.core.exceptions import ValidationError
from django.template import Context, Template, TemplateSyntaxError
from django.utils.translation import gettext_lazy as _

from apps.core.forms import StyledModelForm

from .models import MessageTemplate

BLOCKED_TAGS = re.compile(r"{%-?\s*(load|include|extends|ssi|debug|csrf_token)\b")


class MessageTemplateForm(StyledModelForm):
    class Meta:
        model = MessageTemplate
        fields = ["code", "channel", "subject_ar", "subject_en", "body_ar", "body_en", "is_active"]

    def _check(self, name):
        text = self.cleaned_data.get(name) or ""
        try:
            Template(text).render(Context({}))
        except TemplateSyntaxError as exc:
            raise ValidationError(_("The text has a placeholder error: %(e)s") % {"e": exc}) from exc
        if BLOCKED_TAGS.search(text):
            # Templates are edited by staff but rendered for every patient; keep them to plain {{ placeholders }}.
            raise ValidationError(_("Only {{ placeholders }} and simple conditions are allowed."))
        return text

    def clean_body_ar(self):
        return self._check("body_ar")

    def clean_body_en(self):
        return self._check("body_en")

    def clean_subject_ar(self):
        return self._check("subject_ar")

    def clean_subject_en(self):
        return self._check("subject_en")
