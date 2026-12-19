"""Patient profile tabs. Each tab is rendered lazily over HTMX by the module that owns the data."""

from django.utils.translation import gettext_lazy as _


def _overview(request, patient):
    return "patients/tabs/overview.html", {}


def _timeline(request, patient):
    from apps.emr.selectors import patient_timeline

    return "patients/tabs/timeline.html", {"events": patient_timeline(patient)}


def _appointments(request, patient):
    items = patient.appointments.select_related("doctor", "clinic").order_by("-start")[:50]
    return "patients/tabs/appointments.html", {"items": items}


def _visits(request, patient):
    from apps.emr.selectors import patient_vitals_series

    visits = (
        patient.visits.select_related("doctor", "clinic")
        .prefetch_related("diagnoses__code")
        .order_by("-started_at")[:50]
    )
    return "patients/tabs/visits.html", {"items": visits, "vitals": patient_vitals_series(patient)}


def _lab(request, patient):
    from apps.laboratory.selectors import patient_result_series

    orders = patient.lab_orders.prefetch_related("items__test").order_by("-created_at")[:30]
    return "patients/tabs/lab.html", {"items": orders, "series": patient_result_series(patient)}


def _radiology(request, patient):
    return "patients/tabs/radiology.html", {
        "items": patient.rad_orders.select_related("exam").order_by("-created_at")[:30]
    }


def _prescriptions(request, patient):
    items = patient.prescriptions.select_related("doctor").prefetch_related("items__item").order_by("-created_at")[:30]
    return "patients/tabs/prescriptions.html", {"items": items}


def _billing(request, patient):
    from apps.billing.models import PatientInsurance

    return "patients/tabs/billing.html", {
        "invoices": patient.invoices.order_by("-created_at")[:30],
        "policies": PatientInsurance.objects.filter(patient=patient).select_related("plan__company"),
        "unbilled": patient.charges.filter(status="pending").count(),
    }


def _attachments(request, patient):
    from .forms import AttachmentForm

    return "patients/tabs/attachments.html", {
        "items": patient.attachments.all(),
        "form": AttachmentForm(request=request),
    }


TABS = [
    ("overview", _("Overview"), "user", "patients.view_patient", _overview),
    ("timeline", _("Timeline"), "history", "emr.view_visit", _timeline),
    ("appointments", _("Appointments"), "calendar-days", "appointments.view_appointment", _appointments),
    ("visits", _("Visits"), "clipboard-plus", "emr.view_visit", _visits),
    ("lab", _("Lab results"), "flask-conical", "laboratory.view_laborder", _lab),
    ("radiology", _("Radiology"), "scan-line", "radiology.view_radorder", _radiology),
    ("prescriptions", _("Prescriptions"), "pill", "emr.view_prescription", _prescriptions),
    ("billing", _("Billing & insurance"), "receipt", "billing.view_invoice", _billing),
    ("attachments", _("Attachments"), "paperclip", "patients.view_patientattachment", _attachments),
]


def visible_tabs(user):
    return [t for t in TABS if user.has_perm(t[3])]
