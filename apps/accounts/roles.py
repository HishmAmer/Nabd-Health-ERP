"""Built-in roles and their permission grants.

Grant syntax: ``"app.model:actions"`` where model may be ``*`` and actions are letters:
v=view a=add c=change d=delete p=approve r=print. Groups are kept in sync by ``setup_roles``.
"""

from django.utils.translation import gettext_lazy as _

ROLE_LABELS = {
    "system_admin": _("System administrator"),
    "complex_manager": _("Complex manager"),
    "doctor": _("Doctor"),
    "nurse": _("Nurse"),
    "reception": _("Reception"),
    "lab_tech": _("Lab technician"),
    "radiology_tech": _("Radiology technician"),
    "pharmacist": _("Pharmacist"),
    "storekeeper": _("Storekeeper"),
    "accountant": _("Accountant"),
    "hr": _("Human resources"),
    "cashier": _("Cashier"),
}

ACTION_CODES = {"v": "view", "a": "add", "c": "change", "d": "delete", "p": "approve", "r": "print"}

ROLE_GRANTS = {
    "system_admin": ["*.*:vacdpr"],
    "complex_manager": [
        "*.*:vpr",
        "core.*:vacd",
        "accounts.user:vac",
        "billing.refund:vacp",
        "billing.invoice:p",
        "inventory.purchaserequest:p",
        "hr.leaverequest:p",
        "hr.payrollrun:p",
        "assets.*:vac",
        "finance.fiscalperiod:vacp",
        "notifications.messagetemplate:vac",
        "reports.reportaccess:v",
    ],
    "doctor": [
        "patients.*:vr",
        "patients.patientattachment:va",
        "patients.allergy:vacd",
        "appointments.*:v",
        "appointments.appointment:c",
        "emr.*:vacr",
        "emr.visit:p",
        "emr.prescription:p",
        "laboratory.laborder:var",
        "laboratory.labtest:v",
        "laboratory.labpanel:v",
        "laboratory.laborderitem:v",
        "radiology.radorder:var",
        "radiology.radexam:v",
        "inventory.item:v",
        "pharmacy.druginteraction:v",
        "hr.employee:v",
        "core.clinic:v",
        "reports.reportaccess:v",
    ],
    "nurse": [
        "patients.*:vr",
        "patients.allergy:vac",
        "appointments.*:vc",
        "emr.visit:vc",
        "emr.*:v",
        "laboratory.laborder:v",
        "radiology.radorder:v",
        "core.clinic:v",
        "hr.employee:v",
    ],
    "reception": [
        "patients.*:vacr",
        "appointments.*:vacdr",
        "billing.invoice:vr",
        "billing.patientinsurance:vac",
        "billing.insuranceplan:v",
        "billing.insurancecompany:v",
        "billing.preauthorization:vac",
        "core.clinic:v",
        "hr.employee:v",
        "emr.visit:v",
    ],
    "lab_tech": [
        "patients.patient:v",
        "laboratory.*:vacr",
        "laboratory.laborder:p",
        "laboratory.laborderitem:p",
        "core.clinic:v",
    ],
    "radiology_tech": ["patients.patient:v", "radiology.*:vacr", "radiology.radorder:p", "core.clinic:v"],
    "pharmacist": [
        "patients.patient:v",
        "emr.prescription:v",
        "emr.prescriptionitem:v",
        "pharmacy.*:vacpr",
        "inventory.item:vac",
        "inventory.stockbatch:v",
        "inventory.warehouse:v",
        "inventory.stockmove:v",
        "inventory.purchaserequest:va",
        "billing.invoice:v",
    ],
    "storekeeper": [
        "inventory.*:vacr",
        "inventory.stockcount:p",
        "inventory.stocktransfer:p",
        "assets.asset:vac",
        "assets.assetcategory:v",
        "assets.maintenanceticket:vac",
    ],
    "accountant": [
        "finance.*:vacpr",
        "billing.*:vr",
        "billing.claim:vacp",
        "inventory.supplierpayment:vac",
        "inventory.supplierinvoice:vacpr",
        "inventory.supplier:v",
        "hr.payrollrun:vr",
        "hr.payslip:vr",
        "hr.commission:v",
        "assets.*:vr",
        "assets.asset:p",
        "assets.depreciationentry:vac",
        "reports.reportaccess:v",
        "patients.patient:v",
    ],
    "hr": ["hr.*:vacdpr", "accounts.user:v", "core.clinic:v", "reports.reportaccess:v"],
    "cashier": [
        "patients.patient:v",
        "billing.invoice:vacr",
        "billing.chargeitem:vac",
        "billing.serviceitem:v",
        "billing.payment:vacr",
        "billing.cashiershift:vacr",
        "billing.refund:va",
        "billing.patientinsurance:v",
        "billing.servicepriceitem:v",
        "pharmacy.dispense:v",
    ],
}

# Whoever works with equipment can report a fault; the storekeeper and manager handle the repair.
for _role in ("doctor", "nurse", "reception", "lab_tech", "radiology_tech", "pharmacist", "cashier"):
    ROLE_GRANTS[_role] += ["assets.asset:v", "assets.maintenanceticket:va"]

# The reports index lists only the reports whose data the user may already see.
for _role in ROLE_GRANTS:
    if "reports.reportaccess:v" not in ROLE_GRANTS[_role]:
        ROLE_GRANTS[_role].append("reports.reportaccess:v")

# Revenue, margin and commission figures are management information, not front-desk data.
for _role in ("complex_manager", "accountant"):
    ROLE_GRANTS[_role].append("reports.view_financial_reports")
