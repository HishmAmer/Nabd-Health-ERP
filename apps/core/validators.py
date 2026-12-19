from django.conf import settings
from django.core.exceptions import ValidationError
from django.utils.deconstruct import deconstructible
from django.utils.translation import gettext_lazy as _

DOCUMENTS = ("pdf", "jpg", "jpeg", "png", "webp", "doc", "docx", "xls", "xlsx", "txt")
IMAGES = ("jpg", "jpeg", "png", "webp", "gif", "dcm", "pdf")


@deconstructible
class UploadValidator:
    """Allow-list by extension and a size cap; content is served as attachments, never executed."""

    def __init__(self, extensions=DOCUMENTS):
        self.extensions = tuple(extensions)

    def __call__(self, file):
        ext = file.name.rsplit(".", 1)[-1].lower() if "." in file.name else ""
        if ext not in self.extensions:
            raise ValidationError(
                _("File type not allowed. Allowed: %(types)s") % {"types": ", ".join(self.extensions)}
            )
        limit = getattr(settings, "MAX_UPLOAD_MB", 15)
        if file.size and file.size > limit * 1024 * 1024:
            raise ValidationError(_("File is larger than %(mb)s MB.") % {"mb": limit})

    def __eq__(self, other):
        return isinstance(other, UploadValidator) and other.extensions == self.extensions
