import contextlib

from django.urls import NoReverseMatch, reverse
from django.utils.translation import gettext_lazy as _

# (section label, [(label, icon, url name, permission)])
NAVIGATION = [
    (
        None,
        [
            (_("Dashboard"), "layout-dashboard", "reports:dashboard", None),
            (_("My day"), "stethoscope", "reports:doctor_dashboard", "emr.view_visit"),
        ],
    ),
    (
        _("Patients"),
        [
            (_("Patients"), "users", "patients:patient_list", "patients.view_patient"),
            (_("Appointments"), "calendar-days", "appointments:calendar", "appointments.view_appointment"),
            (_("Waiting list"), "list-ordered", "appointments:queue", "appointments.view_appointment"),
            (_("Visits"), "clipboard-pulse", "emr:visit_list", "emr.view_visit"),
        ],
    ),
    (
        _("Diagnostics"),
        [
            (_("Laboratory"), "flask-conical", "laboratory:worklist", "laboratory.view_laborder"),
            (_("Radiology"), "scan-line", "radiology:worklist", "radiology.view_radorder"),
        ],
    ),
    (
        _("Pharmacy & stores"),
        [
            (_("Pharmacy"), "pill", "pharmacy:home", "pharmacy.view_dispense"),
            (_("Inventory"), "boxes", "inventory:home", "inventory.view_item"),
            (_("Purchasing"), "shopping-cart", "inventory:purchaseorder_list", "inventory.view_purchaseorder"),
        ],
    ),
    (
        _("Finance"),
        [
            (_("Billing"), "receipt", "billing:invoice_list", "billing.view_invoice"),
            (_("Cashier"), "wallet", "billing:cashier", "billing.view_payment"),
            (_("Insurance"), "shield-check", "billing:claim_list", "billing.view_claim"),
            (_("Accounting"), "landmark", "finance:home", "finance.view_journalentry"),
        ],
    ),
    (
        _("Administration"),
        [
            (_("Human resources"), "id-card", "hr:home", "hr.view_employee"),
            (_("Assets"), "wrench", "assets:asset_list", "assets.view_asset"),
            (_("Reports"), "chart-column", "reports:index", "reports.view_reportaccess"),
            (_("Notifications"), "bell-ring", "notifications:message_list", "notifications.view_message"),
            (_("Users"), "user-cog", "accounts:user_list", "accounts.view_user"),
            (_("Settings"), "settings", "core:settings", "core.change_clinicsettings"),
        ],
    ),
]


def build_navigation(request):
    user = request.user
    path = request.path
    sections = []
    for title, items in NAVIGATION:
        visible = []
        for label, icon, url_name, perm in items:
            if perm and not user.has_perm(perm):
                continue
            try:
                url = reverse(url_name)
            except NoReverseMatch:
                continue
            visible.append({"label": label, "icon": icon, "url": url, "active": False})
        if visible:
            sections.append({"title": title, "items": visible})
    # Longest matching prefix wins so "/billing/cashier/" does not also light up "/billing/".
    best = None
    for section in sections:
        for item in section["items"]:
            if (
                path.startswith(item["url"])
                and item["url"] != "/"
                and (best is None or len(item["url"]) > len(best["url"]))
            ):
                best = item
    if best:
        best["active"] = True
    elif sections and path == "/":
        sections[0]["items"][0]["active"] = True
    return sections


def search_screens(user, q):
    q = q.lower()
    results = []
    for _title, items in NAVIGATION:
        for label, icon, url_name, perm in items:
            if perm and not user.has_perm(perm):
                continue
            if q in str(label).lower():
                with contextlib.suppress(NoReverseMatch):
                    results.append({"label": label, "icon": icon, "url": reverse(url_name)})
    return results
