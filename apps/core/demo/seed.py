"""Builds a believable six-month history by driving the real services day by day.

Each step runs with the clock moved to the moment it would have happened, so numbering, journal dates,
created_at stamps, payroll periods and depreciation all line up as if the complex had been live.
"""

import calendar
import datetime as dt
import logging
import random
from contextlib import contextmanager
from decimal import Decimal
from types import SimpleNamespace

import time_machine
from auditlog.context import disable_auditlog
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from apps.core.context import reset_current_request, set_current_request

from . import data

D = Decimal
TZ = timezone.get_current_timezone


def at(day, hour=9, minute=0):
    return timezone.make_aware(dt.datetime.combine(day, dt.time(hour, minute)), TZ())


@contextmanager
def clock(moment):
    with time_machine.travel(moment, tick=False):
        yield


@contextmanager
def acting(user):
    """Services stamp created_by from the current request; give them one."""
    token = set_current_request(SimpleNamespace(user=user))
    try:
        yield
    finally:
        reset_current_request(token)


def month_end(day):
    return day.replace(day=calendar.monthrange(day.year, day.month)[1])


class Seeder:
    def __init__(self, days=182, patients=300, seed=2026, log=print):
        self.rng = random.Random(seed)
        self.today = timezone.localdate()
        self.start = self.today - dt.timedelta(days=days)
        self.n_patients = patients
        self.log = log
        self.users = {}
        self.stats = {"visits": 0, "lab": 0, "rad": 0, "dispense": 0, "otc": 0, "skipped": 0}

    # ------------------------------------------------------------------ setup

    def run(self):
        from celery import current_app

        # Messages (SMS, e-mail) are sent inline with the console backends instead of piling up in Redis.
        current_app.conf.task_always_eager = True
        self._quiet_broadcasts()
        for name in ("apps.notifications", "celery"):
            logging.getLogger(name).setLevel(logging.WARNING)
        # Backfilled history carries no audit trail (it never happened); today's activity is audited as usual.
        with disable_auditlog():
            self.backfill()
        self.simulate_today()
        self.log(
            "Done. Visits {visits}, lab orders {lab}, imaging {rad}, dispenses {dispense}, counter sales {otc}.".format(
                **self.stats
            )
        )

    def backfill(self):
        with clock(at(self.start - dt.timedelta(days=30), 8)):
            self.setup()
        self.log(f"Set-up done: {len(self.patients_due)} patients to register over the period.")
        day = self.start
        while day < self.today:
            if day.weekday() != 4:  # Friday is the weekly closing day
                self.simulate_day(day)
            if day == month_end(day):
                self.close_month(day)
            day += dt.timedelta(days=1)
            if day.day == 1:
                self.log(f"  … {day:%Y-%m} — visits so far {self.stats['visits']}")

    def _quiet_broadcasts(self):
        from apps.appointments import services as appt

        appt.broadcast_refresh = lambda *a, **k: None
        appt.broadcast_call = lambda *a, **k: None

    def setup(self):
        from apps.accounts.services import sync_roles
        from apps.laboratory.catalogue import load_catalogue

        sync_roles()
        load_catalogue()
        self.setup_core()
        self.setup_hr_and_users()
        self.setup_insurance()
        self.setup_inventory()
        self.setup_patients()
        self.opening_balances()

    def setup_core(self):
        from apps.core.models import Branch, Clinic, ClinicSettings, Specialty

        cs = ClinicSettings.load()
        cs.name_ar, cs.name_en = "مجمع نبض الطبي", "Nabd Medical Complex"
        cs.tax_number, cs.commercial_registration = "300000000000003", "1010000000"
        cs.phone, cs.email, cs.address = "920000000", "info@nabd.example", "الرياض، المملكة العربية السعودية"
        cs.save()
        self.branches = {}
        for code, ar, en, address, phone in data.BRANCHES:
            self.branches[code], _ = Branch.objects.update_or_create(
                code=code, defaults={"name_ar": ar, "name_en": en, "address": address, "phone": phone}
            )
        self.specialties = {}
        self.dx_prefixes = {}
        for code, ar, en, prefixes in data.SPECIALTIES:
            self.specialties[code], _ = Specialty.objects.update_or_create(
                code=code, defaults={"name_ar": ar, "name_en": en}
            )
            self.dx_prefixes[code] = prefixes
        self.clinics = {}
        for branch, code, spec, room in data.CLINICS:
            s = self.specialties[spec]
            self.clinics[code], _ = Clinic.objects.update_or_create(
                code=code,
                defaults={
                    "branch": self.branches[branch],
                    "specialty": s,
                    "name_ar": f"عيادة {s.name_ar}",
                    "name_en": f"{s.name_en} clinic",
                    "room": room,
                },
            )

    def _user(self, username, role, branch, full_name_ar="", superuser=False):
        from apps.accounts.models import User
        from apps.accounts.services import create_user

        if superuser:
            user = User.objects.create_superuser(username, f"{username}@nabd.example", data.DEMO_PASSWORD)
            user.all_branches, user.branch, user.full_name_ar = True, branch, full_name_ar
            user.save()
        else:
            user = create_user(
                username,
                data.DEMO_PASSWORD,
                roles=[role],
                branch=branch,
                full_name_ar=full_name_ar,
                email=f"{username}@nabd.example",
                all_branches=role in ("complex_manager", "accountant", "hr"),
            )
        self.users[username] = user
        return user

    def setup_hr_and_users(self):
        from apps.appointments.models import DoctorSchedule
        from apps.hr.models import CommissionRule, Department, Doctor, Employee, JobTitle

        jobs = {}
        for code, ar, en in data.JOB_TITLES:
            jobs[code], _ = JobTitle.objects.get_or_create(code=code, defaults={"name_ar": ar, "name_en": en})
        depts = {}
        for b in self.branches.values():
            for code, ar, en in data.DEPARTMENTS:
                depts[(b.code, code)], _ = Department.objects.get_or_create(
                    branch=b, code=f"{b.code}-{code}", defaults={"name_ar": ar, "name_en": en}
                )
        dept_for = {
            "doctor": "MED",
            "nurse": "NUR",
            "lab": "DIAG",
            "radiology": "DIAG",
            "pharmacist": "PHA",
            "store": "PHA",
        }
        hired = self.start - dt.timedelta(days=400)

        self.doctors = []
        for i, (clinic_code, ar, en, gender, fee, fu, evening) in enumerate(data.DOCTORS):
            clinic = self.clinics[clinic_code]
            branch = clinic.branch
            user = (
                self._user("doctor", "doctor", branch, ar)
                if i == 0
                else self._user(f"dr.{en.split()[0].lower()}", "doctor", branch, ar)
            )
            # A few licences run out soon, so the HR alerts and report have something to show.
            expiry = self.today + dt.timedelta(days=[20, 45, 400, 300, 700][i % 5] + i)
            doc = Doctor.objects.create(
                branch=branch,
                user=user,
                name_ar=ar,
                name_en=en,
                gender=gender,
                kind="doctor",
                nationality="SA" if i % 4 else "EG",
                national_id=f"1{i:03d}{self.rng.randint(100000, 999999)}",
                date_of_birth=dt.date(1975 + i % 15, 1 + i % 12, 10),
                mobile=f"0551{i:06d}",
                specialty=clinic.specialty,
                clinic=clinic,
                department=depts[(branch.code, "MED")],
                job_title=jobs["doctor"],
                consultation_fee=D(fee),
                follow_up_fee=D(fu),
                hire_date=hired,
                basic_salary=D(18000 + 1000 * (i % 6)),
                housing_allowance=D(4500),
                transport_allowance=D(1000),
                license_number=f"SCFHS-{14000 + i * 37}",
                license_expiry=expiry,
                commission_percent=D(10),
                bank_iban=f"SA03800000000608010{i:05d}",
            )
            hours = (16, 22) if evening else (9, 17)
            for weekday in (6, 0, 1, 2, 3):  # Sunday to Thursday
                DoctorSchedule.objects.create(
                    branch=branch,
                    doctor=doc,
                    clinic=clinic,
                    weekday=weekday,
                    start_time=dt.time(hours[0]),
                    end_time=dt.time(hours[1]),
                    slot_minutes=20,
                )
            self.doctors.append(doc)
        CommissionRule.objects.get_or_create(doctor=None, category="lab", defaults={"percent": D(5)})
        CommissionRule.objects.get_or_create(doctor=None, category="radiology", defaults={"percent": D(5)})
        CommissionRule.objects.get_or_create(doctor=None, category="pharmacy", defaults={"percent": D(0)})

        for n, (username, role, ar, en, branch_code, job) in enumerate(data.STAFF):
            if role == "doctor":
                continue
            branch = self.branches[branch_code]
            user = self._user(username, role, branch, ar or "", superuser=role == "system_admin")
            if role == "system_admin":
                continue
            Employee.objects.create(
                branch=branch,
                user=user,
                name_ar=ar,
                name_en=en,
                kind={"nurse": "nurse", "lab": "technician", "radiology": "technician", "pharmacist": "pharmacist"}.get(
                    job, "admin"
                ),
                gender="F" if n % 3 == 0 else "M",
                nationality="SA" if n % 3 else "PH",
                national_id=f"2{n:03d}{self.rng.randint(100000, 999999)}",
                mobile=f"0552{n:06d}",
                department=depts[(branch.code, dept_for.get(job, "ADM"))],
                job_title=jobs[job],
                hire_date=hired + dt.timedelta(days=n * 9),
                basic_salary=D({"manager": 22000, "accountant": 11000, "pharmacist": 12000}.get(job, 7000)),
                housing_allowance=D(2000),
                transport_allowance=D(600),
                license_number=f"SCFHS-{20000 + n * 13}" if job in ("nurse", "lab", "radiology", "pharmacist") else "",
                license_expiry=(
                    self.today + dt.timedelta(days=200 + n * 20)
                    if job in ("nurse", "lab", "radiology", "pharmacist")
                    else None
                ),
                bank_iban=f"SA03800000000608020{n:05d}",
            )
        self.by_branch = {
            code: {
                "nurse": self.users["nurse" if code == "RYD" else "nurse.jed"],
                "reception": self.users["reception" if code == "RYD" else "reception.jed"],
                "lab": self.users["lab" if code == "RYD" else "lab.jed"],
                "radiology": self.users["radiology" if code == "RYD" else "radiology.jed"],
                "pharmacist": self.users["pharmacist" if code == "RYD" else "pharmacist.jed"],
                "cashier": self.users["cashier" if code == "RYD" else "cashier.jed"],
            }
            for code in self.branches
        }

    def setup_insurance(self):
        from apps.billing.models import InsuranceCompany, InsurancePlan

        self.plans = []
        for code, ar, en, plans in data.INSURERS:
            company, _ = InsuranceCompany.objects.get_or_create(
                code=code,
                defaults={"name_ar": ar, "name_en": en, "payer_id": f"{code}-001", "payment_terms_days": 60},
            )
            for name, coins, cap, limit in plans:
                self.plans.append(
                    InsurancePlan.objects.create(
                        company=company,
                        name=name,
                        coinsurance_percent=D(coins),
                        max_patient_share=D(cap),
                        annual_limit=D(limit),
                    )
                )

    def setup_inventory(self):
        from apps.inventory.models import Item, ItemCategory, Supplier, UnitOfMeasure, Warehouse

        units = {}
        for code, ar, en in [
            ("tab", "قرص", "Tablet"),
            ("cap", "كبسولة", "Capsule"),
            ("btl", "عبوة", "Bottle"),
            ("tube", "أنبوب", "Tube"),
            ("inh", "بخاخ", "Inhaler"),
            ("amp", "أمبولة", "Ampoule"),
            ("sach", "كيس", "Sachet"),
            ("box", "علبة", "Box"),
            ("pcs", "قطعة", "Piece"),
            ("pair", "زوج", "Pair"),
            ("bag", "كيس محلول", "Bag"),
            ("pack", "رزمة", "Pack"),
            ("roll", "لفة", "Roll"),
            ("bottle", "قارورة", "Bottle"),
            ("ctn", "كرتون", "Carton"),
        ]:
            units[code], _ = UnitOfMeasure.objects.get_or_create(code=code, defaults={"name_ar": ar, "name_en": en})
        cats = {}
        for code, ar, en in [
            ("DRUG", "أدوية", "Medicines"),
            ("SUP", "مستلزمات طبية", "Medical supplies"),
            ("GEN", "مواد عامة", "General supplies"),
        ]:
            cats[code], _ = ItemCategory.objects.get_or_create(code=code, defaults={"name_ar": ar, "name_en": en})
        self.suppliers = [
            Supplier.objects.get_or_create(code=c, defaults={"name": n, "vat_number": v, "payment_terms_days": 45})[0]
            for c, n, v in data.SUPPLIERS
        ]
        self.warehouses = {}
        for code, b in self.branches.items():
            self.warehouses[(code, "main")] = Warehouse.objects.get_or_create(
                code=f"{code}-MAIN",
                defaults={"branch": b, "name_ar": f"المستودع الرئيسي - {b.name_ar}", "kind": "main"},
            )[0]
            self.warehouses[(code, "pharmacy")] = Warehouse.objects.get_or_create(
                code=f"{code}-PH", defaults={"branch": b, "name_ar": f"الصيدلية - {b.name_ar}", "kind": "pharmacy"}
            )[0]

        form_unit = {
            "tablet": "tab",
            "capsule": "cap",
            "syrup": "btl",
            "cream": "tube",
            "inhaler": "inh",
            "injection": "amp",
            "drops": "btl",
            "sachet": "sach",
        }
        self.drugs, self.drug_by_generic, self.supplies = [], {}, []
        n = 0
        for en, ar, generic, strengths, form, price, otc, controlled, allergy in data.DRUGS:
            for k, strength in enumerate(strengths):
                n += 1
                sale = D(price) * (D("1.6") if k else 1)
                item = Item.objects.create(
                    sku=f"DRG-{n:04d}",
                    name_ar=ar,
                    name_en=en,
                    category=cats["DRUG"],
                    kind="medical",
                    is_drug=True,
                    generic_name=generic,
                    strength=strength,
                    dosage_form=form,
                    allergy_class=allergy,
                    is_controlled=controlled,
                    otc_allowed=otc and not controlled,
                    unit=units[form_unit[form]],
                    purchase_unit=units["ctn"] if form in ("tablet", "capsule") else units[form_unit[form]],
                    purchase_factor=D(30) if form in ("tablet", "capsule") else D(1),
                    reorder_level=D(120) if form in ("tablet", "capsule") else D(15),
                    sale_price=sale.quantize(D("0.01")),
                    avg_cost=(sale * D("0.62")).quantize(D("0.01")),
                    vat_applicable=False,  # prescription medicines are zero-rated in this demo
                )
                self.drugs.append(item)
                self.drug_by_generic.setdefault(generic, []).append(item)
        for i, (en, ar, unit, price, factor) in enumerate(data.SUPPLIES, 1):
            for size, mult in (("", 1), (" (كبير)", 2)) if i % 3 == 0 else (("", 1),):
                self.supplies.append(
                    Item.objects.create(
                        sku=f"SUP-{len(self.supplies) + 1:04d}",
                        name_ar=ar + size,
                        name_en=en + (" (large)" if size else ""),
                        category=cats["SUP"],
                        kind="medical",
                        unit=units.get(unit, units["pcs"]),
                        purchase_unit=units["ctn"],
                        purchase_factor=D(factor),
                        reorder_level=D(factor * 2),
                        sale_price=D(price * mult),
                        avg_cost=(D(price * mult) * D("0.55")).quantize(D("0.01")),
                    )
                )
        general = [
            ("ورق طباعة A4", "A4 printing paper", "box"),
            ("حبر طابعة", "Printer toner", "pcs"),
            ("مناديل ورقية", "Tissue boxes", "ctn"),
            ("منظف أسطح", "Surface cleaner", "bottle"),
            ("أكياس نفايات عامة", "General waste bags", "roll"),
            ("أكواب ورقية", "Paper cups", "pack"),
            ("ملفات مرضى", "Patient folders", "pack"),
            ("بطاقات مرضى بلاستيكية", "Plastic patient cards", "box"),
            ("ورق حراري للفواتير", "Thermal receipt rolls", "box"),
            ("بطاريات", "Batteries", "pack"),
        ]
        target = 200 - len(self.drugs) - len(self.supplies)
        for i in range(max(target, len(general))):
            ar, en, unit = general[i % len(general)]
            suffix = f" - {i // len(general) + 1}" if i >= len(general) else ""
            self.supplies.append(
                Item.objects.create(
                    sku=f"GEN-{i + 1:04d}",
                    name_ar=ar + suffix,
                    name_en=en + suffix,
                    category=cats["GEN"],
                    kind="non_medical",
                    unit=units.get(unit, units["pcs"]),
                    reorder_level=D(10),
                    sale_price=D(0),
                    avg_cost=D(12 + i % 30),
                )
            )

    def _patient_name(self, gender):
        first = self.rng.choice(data.FIRST_MALE if gender == "M" else data.FIRST_FEMALE)
        father = self.rng.choice(data.FIRST_MALE)
        family = self.rng.choice(data.FAMILIES)
        return f"{first[0]} {father[0]} {family[0]}", f"{first[1]} {father[1]} {family[1]}"

    def setup_patients(self):
        """Plan who registers when; the records are created on that day so the 'new patients' trend is real."""
        days = [
            self.start + dt.timedelta(days=self.rng.randint(0, (self.today - self.start).days - 1))
            for _ in range(self.n_patients)
        ]
        # A third of the files existed before the period, as at any running complex.
        self.patients_due = sorted(days[self.n_patients // 3 :])
        self.patients = {code: [] for code in self.branches}
        for _ in range(self.n_patients // 3):
            self._register(None)

    def _register(self, branch_code):
        from apps.billing.models import PatientInsurance
        from apps.patients.models import Allergy, Patient

        gender = self.rng.choice("MF")
        ar, en = self._patient_name(gender)
        branch_code = branch_code or self.rng.choice(list(self.branches))
        nat = self.rng.choice(data.NATIONALITIES)
        idx = Patient.objects.count() + 1
        child = self.rng.random() < 0.22
        age = self.rng.randint(1, 14) if child else self.rng.randint(18, 78)
        p = Patient.objects.create(
            name_ar=ar,
            name_en=en,
            gender=gender,
            date_of_birth=self.today - dt.timedelta(days=age * 365 + self.rng.randint(0, 364)),
            id_type="national" if nat == "SA" else "iqama",
            national_id=f"{1 if nat == 'SA' else 2}{idx:04d}{self.rng.randint(10000, 99999)}",
            nationality=nat,
            mobile=f"05{self.rng.choice('03456789')}{idx:07d}",
            blood_type=self.rng.choice(["O+", "A+", "B+", "O-", "AB+", "A-"]),
            registered_branch=self.branches[branch_code],
            preferred_language="ar" if nat in ("SA", "EG", "YE", "SY", "SD", "JO") else "en",
        )
        if self.rng.random() < 0.08:
            Allergy.objects.create(
                patient=p, kind="drug", allergen=self.rng.choice(["Penicillin", "Sulfa", "NSAIDs"]), severity="severe"
            )
        if self.rng.random() < 0.45:
            plan = self.rng.choice(self.plans)
            PatientInsurance.objects.create(
                patient=p,
                plan=plan,
                member_no=f"{plan.company.code}{idx:07d}",
                policy_no=f"POL-{plan.company.code}-{2026}",
                valid_from=self.start - dt.timedelta(days=200),
                valid_to=self.today + dt.timedelta(days=200),
                is_primary=True,
            )
        p.home = branch_code
        self.patients[branch_code].append(p)
        return p

    def opening_balances(self):
        from apps.finance.services import post_entry

        admin = self.users["admin"]
        for b in self.branches.values():
            post_entry(
                branch=b,
                description="رصيد افتتاحي",
                lines=[
                    {"account": "BANK", "debit": D(3_000_000)},
                    {"account": "CASH", "debit": D(20_000)},
                    {"account": "CAPITAL", "credit": D(3_020_000)},
                ],
                date=self.start - dt.timedelta(days=30),
                user=admin,
                kind="manual",
            )
        with acting(admin):
            self.buy_stock(self.start - dt.timedelta(days=25), initial=True)
            self.buy_assets(self.start - dt.timedelta(days=28))

    # ------------------------------------------------------------------ purchasing and assets

    def buy_stock(self, day, initial=False):
        from apps.inventory import selectors as inv_sel
        from apps.inventory import services as inv
        from apps.inventory.models import PurchaseOrder, PurchaseOrderLine

        store, manager, accountant = self.users["storekeeper"], self.users["manager"], self.users["accountant"]
        for code in self.branches:
            low = None if initial else {i.pk for i in inv_sel.low_stock(self.branches[code])}
            chunks = []
            for pool in (self.drugs, self.supplies):
                items = [i for i in pool if low is None or i.pk in low]
                chunks += [items[g : g + 40] for g in range(0, len(items), 40)]
            for group, chunk in enumerate(chunks):
                supplier = self.suppliers[group % len(self.suppliers)]
                with clock(at(day, 10)), acting(store):
                    wh = self.warehouses[(code, "pharmacy")] if chunk[0].is_drug else self.warehouses[(code, "main")]
                    po = PurchaseOrder.objects.create(
                        branch=self.branches[code], supplier=supplier, warehouse=wh, created_by=store
                    )
                    for item in chunk:
                        factor = item.purchase_factor or D(1)
                        packs = D(self.rng.randint(8, 14)) if factor > 1 else D(self.rng.randint(60, 120))
                        PurchaseOrderLine.objects.create(
                            order=po,
                            item=item,
                            quantity=packs,
                            factor=factor,
                            unit_price=(item.avg_cost * factor).quantize(D("0.01")),
                            vat_rate=D(15) if item.vat_applicable else D(0),
                        )
                    inv.recalc_order(po)
                with clock(at(day, 11)), acting(manager):
                    inv.approve_order(po, manager)
                receive_day = day + dt.timedelta(days=2)
                with clock(at(receive_day, 9)), acting(store):
                    grn = inv.create_receipt(
                        po,
                        store,
                        [
                            {
                                "order_line": ol,
                                "quantity": ol.quantity,
                                "batch_no": f"B{receive_day:%y%m}{ol.pk:05d}",
                                "expiry_date": receive_day + dt.timedelta(days=self.rng.choice([75, 200, 400, 700])),
                            }
                            for ol in po.lines.all()
                        ],
                        supplier_reference=f"DN-{po.pk:05d}",
                    )
                    inv.post_receipt(grn, store)
                with clock(at(receive_day, 13)), acting(accountant):
                    sinv = inv.invoice_from_receipt(grn, f"INV-{supplier.code}-{grn.pk:05d}", receive_day)
                    inv.post_invoice(sinv, accountant)
                pay_day = min(receive_day + dt.timedelta(days=30), self.today - dt.timedelta(days=1))
                if pay_day > receive_day:
                    with clock(at(pay_day, 12)), acting(accountant):
                        sinv.refresh_from_db()
                        inv.pay_supplier(
                            supplier=supplier,
                            amount=sinv.balance,
                            user=accountant,
                            invoice=sinv,
                            reference=f"TRF-{sinv.pk:05d}",
                            branch=self.branches[code],
                        )

    def buy_assets(self, day):
        from apps.assets import services as asvc
        from apps.assets.models import Asset, AssetCategory

        manager = self.users["manager"]
        self.assets = []
        for code, b in self.branches.items():
            for cat, ar, en, cost in data.ASSETS:
                if code == "JED" and cat in ("imaging",) and "صوتية" not in ar:
                    continue  # Jeddah sends X-rays to Riyadh
                with clock(at(day, 10)), acting(manager):
                    a = Asset(
                        branch=b,
                        name_ar=ar,
                        name_en=en,
                        category=AssetCategory.objects.get(code=cat),
                        cost=D(cost),
                        purchase_date=day,
                        in_service_date=day + dt.timedelta(days=3),
                        supplier=self.suppliers[4],
                        serial_no=f"SN{code}{len(self.assets):04d}",
                        manufacturer="—",
                    )
                    asvc.prepare_new_asset(a)
                    a.save()
                    asvc.capitalize(a, manager, "BANK")
                    self.assets.append(a)

    # ------------------------------------------------------------------ one working day

    def simulate_day(self, day):
        from apps.billing import services as bill

        while self.patients_due and self.patients_due[0] <= day:
            self.patients_due.pop(0)
            with clock(at(day, 8)):
                self._register(None)
        shifts = {}
        for code in self.branches:
            cashier = self.by_branch[code]["cashier"]
            with clock(at(day, 8, 30)), acting(cashier):
                shifts[code] = bill.open_shift(cashier, self.branches[code], D(500))
        for doc in self.doctors:
            if self.rng.random() < 0.55:
                self.doctor_day(doc, day)
        for code in self.branches:
            for _ in range(self.rng.randint(1, 4)):
                self.counter_sale(code, day)
            cashier = self.by_branch[code]["cashier"]
            with clock(at(day, 23, 0)), acting(cashier):
                expected = bill.shift_summary(shifts[code])["expected_cash"]
                over = D(self.rng.choice([0] * 12 + [-5, 10, -20]))
                bill.close_shift(shifts[code], cashier, expected + over, notes="" if not over else "فرق عد")

    def _slots(self, doc, day, busy=None):
        sched = doc.schedules.filter(weekday=day.weekday()).first() if hasattr(doc, "schedules") else None
        from apps.appointments.models import DoctorSchedule

        sched = sched or DoctorSchedule.objects.filter(doctor=doc, weekday=day.weekday()).first()
        if sched is None:
            return []
        start = at(day, sched.start_time.hour)
        total = (sched.end_time.hour - sched.start_time.hour) * 3
        busy = busy or self.rng.randint(1, 4)
        picks = sorted(self.rng.sample(range(total), min(busy, total)))
        return [start + dt.timedelta(minutes=20 * i) for i in picks]

    def _pick_patient(self, branch_code, doc):
        from django.utils.timezone import localdate

        pool = self.patients[branch_code] or self.patients[next(iter(self.patients))]
        spec = doc.clinic.specialty.code
        for _ in range(8):
            p = self.rng.choice(pool)
            age = (localdate() - p.date_of_birth).days // 365
            if spec == "pediatrics" and age >= 15:
                continue
            if spec != "pediatrics" and spec not in ("dental", "family", "dermatology", "ent") and age < 15:
                continue
            if spec == "obgyn" and p.gender != "F":
                continue
            return p
        return None

    def doctor_day(self, doc, day):
        from apps.appointments import services as appt_svc

        code = doc.branch.code
        staff = self.by_branch[code]
        for slot in self._slots(doc, day):
            patient = self._pick_patient(code, doc)
            if patient is None:
                continue
            roll = self.rng.random()
            with clock(slot - dt.timedelta(hours=self.rng.choice([2, 5, 26, 72]))), acting(staff["reception"]):
                if roll < 0.1:
                    continue  # a free slot today; walk-ins below fill some of them
                try:
                    a = appt_svc.book_appointment(
                        patient=patient,
                        doctor=doc,
                        clinic=doc.clinic,
                        start=slot,
                        notify=False,
                        source=self.rng.choice(["reception", "reception", "phone", "portal"]),
                    )
                except ValidationError:
                    continue
            if roll < 0.16:
                with clock(slot - dt.timedelta(hours=3)), acting(staff["reception"]):
                    appt_svc.cancel(a, self.rng.choice(["ظرف طارئ", "تحسن المريض", "طلب المريض"]))
                continue
            if roll < 0.24:
                with clock(slot + dt.timedelta(hours=2)), acting(staff["reception"]):
                    appt_svc.mark_no_show(a)
                continue
            self.consult(a, slot, staff)
        if self.rng.random() < 0.2:
            patient = self._pick_patient(code, doc)
            if patient:
                when = at(day, 12 if doc.schedules.first() and doc.schedules.first().start_time.hour < 12 else 19, 10)
                with clock(when), acting(staff["reception"]):
                    a = appt_svc.register_walk_in(patient=patient, doctor=doc, clinic=doc.clinic)
                self.consult(a, when, staff, walk_in=True)

    def consult(self, a, slot, staff, walk_in=False):
        from apps.appointments import services as appt_svc
        from apps.emr import services as emr
        from apps.emr.models import ICD10Code

        doc_user = a.doctor.user
        t = slot - dt.timedelta(minutes=self.rng.randint(5, 20))
        if not walk_in:
            with clock(t), acting(staff["reception"]):
                appt_svc.check_in(a)
        t = max(t, slot) + dt.timedelta(minutes=self.rng.randint(0, 25))
        with clock(t), acting(doc_user):
            appt_svc.call_patient(a)
            visit = appt_svc.start_consultation(a)
        self.stats["visits"] += 1
        p = a.patient
        age = (t.date() - p.date_of_birth).days // 365
        prefixes = self.dx_prefixes[a.clinic.specialty.code]
        prefix = self.rng.choice(prefixes)
        code = ICD10Code.objects.filter(code__startswith=prefix).first() or ICD10Code.objects.first()
        notes = data.DIAGNOSIS_NOTES.get(prefix[:3], ("مراجعة", "Examination unremarkable", "Advice given"))
        if age < 15:
            height = 75 + 6 * age + self.rng.randint(-6, 6)
            bmi = self.rng.uniform(14, 21)
        else:
            height = self.rng.randint(150, 185)
            bmi = self.rng.uniform(19, 33)
        weight = D(round(bmi * (height / 100) ** 2, 1))
        height = D(height)
        with clock(t + dt.timedelta(minutes=2)), acting(staff["nurse"]):
            emr.update_visit(
                visit,
                staff["nurse"],
                {
                    "bp_systolic": self.rng.randint(105, 150 if prefix == "I10" else 132),
                    "bp_diastolic": self.rng.randint(65, 95 if prefix == "I10" else 85),
                    "pulse": self.rng.randint(62, 104),
                    "temperature": D(
                        str(round(self.rng.uniform(36.4, 38.6 if prefix in ("J06", "R50", "J02") else 37.3), 1))
                    ),
                    "weight": weight,
                    "height": height,
                    "spo2": self.rng.randint(95, 100),
                    "respiratory_rate": self.rng.randint(14, 20),
                },
            )
        with clock(t + dt.timedelta(minutes=6)), acting(doc_user):
            emr.update_visit(
                visit,
                doc_user,
                {
                    "chief_complaint": notes[0],
                    "examination": notes[1],
                    "assessment": code.description if hasattr(code, "description") else "",
                    "plan": notes[2],
                },
            )
            emr.add_diagnosis(visit, doc_user, code, primary=True)
        later = t + dt.timedelta(minutes=12)
        self.order_tests(visit, prefix, later, doc_user, staff)
        rx = self.prescribe(visit, prefix, later, doc_user)
        with clock(t + dt.timedelta(minutes=15)), acting(doc_user):
            emr.sign_visit(visit, doc_user)  # signing also closes the appointment
        if rx is not None and self.rng.random() < 0.8:
            self.dispense(rx, t + dt.timedelta(minutes=30), staff)
        self.settle(visit, t + dt.timedelta(minutes=40), staff)

    LAB_BY_DX = {
        "I10": (["CREA", "K", "NA"], []),
        "E11": (["GLU", "HBA1C"], ["KFT"]),
        "E78": ([], ["LIPID"]),
        "J06": ([], ["CBC"]),
        "J20": (["CRP"], ["CBC"]),
        "R50": (["CRP"], ["CBC"]),
        "A09": ([], ["CBC"]),
        "Z34": (["HCG", "HBSAG"], ["CBC"]),
        "O21": (["UGLU", "UPRO"], []),
        "N39": (["UGLU", "UPRO"], []),
        "Z00": (["GLU", "VITD"], ["CBC", "LIPID"]),
        "K29": ([], ["CBC"]),
        "R51": (["ESR"], []),
        "L70": ([], ["LFT"]),
        "M25": (["UA", "CRP"], []),
        "M17": (["ESR"], []),
    }
    RAD_BY_DX = {
        "M54": "XR-LSP",
        "M17": "XR-KNEE",
        "M25": "XR-KNEE",
        "S93": "XR-KNEE",
        "J20": "XR-CHEST",
        "Z34": "US-OB",
        "N92": "US-PELV",
        "K29": "US-ABD",
        "I10": "ECG-12",
        "E11": "ECG-12",
    }
    RX_BY_DX = {
        "I10": ["amlodipine", "losartan"],
        "E11": ["metformin", "gliclazide"],
        "E78": ["atorvastatin"],
        "J06": ["paracetamol", "cetirizine"],
        "J20": ["amoxicillin", "paracetamol"],
        "J01": ["amoxicillin/clavulanate"],
        "J02": ["azithromycin", "paracetamol"],
        "H66": ["amoxicillin", "ciprofloxacin"],
        "A09": ["oral rehydration salts"],
        "K29": ["omeprazole"],
        "K21": ["esomeprazole"],
        "L20": ["hydrocortisone", "cetirizine"],
        "L70": ["adapalene"],
        "B35": ["clotrimazole"],
        "L50": ["loratadine"],
        "L30": ["betamethasone"],
        "M54": ["ibuprofen", "diclofenac"],
        "M17": ["naproxen"],
        "M25": ["diclofenac"],
        "M79": ["ibuprofen"],
        "S93": ["ibuprofen"],
        "K02": ["ibuprofen", "chlorhexidine"],
        "K05": ["chlorhexidine", "metronidazole"],
        "K04": ["amoxicillin"],
        "N39": ["ciprofloxacin"],
        "N76": ["metronidazole"],
        "O21": ["ondansetron"],
        "Z34": ["folic acid", "ferrous sulfate"],
        "J30": ["fluticasone", "loratadine"],
        "R51": ["paracetamol"],
        "R50": ["paracetamol"],
        "N92": ["dydrogesterone"],
    }

    def order_tests(self, visit, prefix, when, doc_user, staff):
        from apps.laboratory import services as lab
        from apps.laboratory.models import LabPanel, LabTest
        from apps.radiology import services as rad
        from apps.radiology.models import RadExam

        tests, panels = self.LAB_BY_DX.get(prefix[:3], ([], []))
        if (tests or panels) and self.rng.random() < 0.55:
            with clock(when), acting(doc_user):
                order = lab.create_lab_order(
                    patient=visit.patient,
                    user=doc_user,
                    visit=visit,
                    tests=LabTest.objects.filter(code__in=tests),
                    panels=LabPanel.objects.filter(code__in=panels),
                    priority="urgent" if self.rng.random() < 0.1 else "routine",
                )
            self.stats["lab"] += 1
            self.run_lab(order, when, staff)
        exam_code = self.RAD_BY_DX.get(prefix[:3])
        if exam_code and self.rng.random() < 0.4:
            exam = RadExam.objects.filter(code=exam_code).first()
            if exam:
                with clock(when + dt.timedelta(minutes=1)), acting(doc_user):
                    orders = rad.create_rad_orders(patient=visit.patient, user=doc_user, exams=[exam], visit=visit)
                self.stats["rad"] += 1
                self.run_rad(orders[0], when, staff)

    def _value(self, test, patient):
        if test.result_type == "choice":
            options = [c.strip() for c in (test.choices or "").split(",") if c.strip()]
            return options[0] if options else "Negative"
        r = test.ranges.filter(gender__in=["", patient.gender]).first()
        if r is None or r.low is None or r.high is None:
            return str(round(self.rng.uniform(1, 10), 1))
        low, high = float(r.low), float(r.high)
        roll = self.rng.random()
        if roll < 0.012 and r.critical_high is not None:
            value = float(r.critical_high) * 1.08
        elif roll < 0.1:
            value = high * self.rng.uniform(1.05, 1.35)
        elif roll < 0.16:
            value = low * self.rng.uniform(0.7, 0.95)
        else:
            value = self.rng.uniform(low, high)
        return str(round(value, test.decimals if hasattr(test, "decimals") else 1))

    def run_lab(self, order, when, staff):
        from apps.laboratory import services as lab

        tech = staff["lab"]
        with clock(when + dt.timedelta(minutes=10)), acting(tech):
            lab.advance(order, tech, "collect")
        with clock(when + dt.timedelta(minutes=25)), acting(tech):
            lab.advance(order, tech, "receive")
        if order.created_at.date() >= self.today:
            return  # today's samples are still in the lab
        done = when + dt.timedelta(minutes=self.rng.randint(60, 200))
        with clock(done), acting(tech):
            items = list(order.items.select_related("test").prefetch_related("test__ranges"))
            lab.enter_results(order, tech, {i.pk: self._value(i.test, order.patient) for i in items})
        with clock(done + dt.timedelta(minutes=15)), acting(tech):
            order.refresh_from_db()
            try:
                lab.verify_order(order, tech)
            except (ValidationError, PermissionDenied):
                self.stats["skipped"] += 1

    def run_rad(self, order, when, staff):
        from apps.radiology import services as rad

        tech = staff["radiology"]
        with clock(when + dt.timedelta(minutes=30)), acting(tech):
            rad.mark_performed(order, tech, study_uid=f"1.2.826.0.1.3680043.10.{order.pk}")
        with clock(when + dt.timedelta(hours=3)), acting(tech):
            rad.save_report(
                order,
                tech,
                findings="No acute abnormality. Normal alignment and soft tissues.",
                impression=self.rng.choice(["Normal study.", "Mild degenerative change.", "No acute findings."]),
            )
        with clock(when + dt.timedelta(hours=3, minutes=20)), acting(tech):
            rad.verify_report(order, tech)

    def prescribe(self, visit, prefix, when, doc_user):
        from apps.emr import services as emr
        from apps.emr.services import PrescriptionBlocked

        generics = self.RX_BY_DX.get(prefix[:3])
        if not generics or self.rng.random() > 0.7:
            return None
        lines = []
        for g in generics:
            items = self.drug_by_generic.get(g)
            if items:
                item = self.rng.choice(items)
                freq = (
                    "od"
                    if g in ("amlodipine", "losartan", "atorvastatin", "folic acid", "loratadine", "cetirizine")
                    else self.rng.choice(["bid", "tid"])
                )
                lines.append(
                    {
                        "item": item,
                        "dose": "1",
                        "frequency": freq,
                        "route": "oral",
                        "duration_days": self.rng.choice([5, 7, 10, 30] if freq == "od" else [3, 5, 7]),
                    }
                )
        if not lines:
            return None
        with clock(when + dt.timedelta(minutes=1)), acting(doc_user):
            try:
                return emr.create_prescription(visit, doc_user, lines)[0]
            except PrescriptionBlocked:
                return None

    def dispense(self, rx, when, staff):
        from apps.pharmacy import services as ph

        pharmacist = staff["pharmacist"]
        with clock(when), acting(pharmacist):
            try:
                with transaction.atomic():
                    ph.dispense_prescription(rx, pharmacist, {i.pk: i.quantity for i in rx.items.all()})
                self.stats["dispense"] += 1
            except ValidationError:
                self.stats["skipped"] += 1

    def counter_sale(self, code, day):
        from apps.pharmacy import services as ph

        pharmacist = self.by_branch[code]["pharmacist"]
        otc = [d for d in self.drugs if d.otc_allowed]
        lines = [(item, self.rng.randint(1, 2)) for item in self.rng.sample(otc, self.rng.randint(1, 3))]
        when = at(day, self.rng.randint(10, 21), self.rng.randint(0, 59))
        with clock(when), acting(pharmacist):
            try:
                with transaction.atomic():
                    sale = ph.sell_otc(pharmacist, lines, self.branches[code], customer_name="عميل نقدي")
                self.stats["otc"] += 1
            except ValidationError:
                self.stats["skipped"] += 1
                return
        # Counter sales are paid at the cashier desk, like any other invoice.
        from apps.billing import services as bill
        from apps.billing.models import Invoice

        cashier = self.by_branch[code]["cashier"]
        with clock(when + dt.timedelta(minutes=3)), acting(cashier):
            inv = Invoice.objects.filter(notes=sale.number, status="issued").first()
            if inv is not None and inv.balance > 0:
                bill.record_payments(
                    inv, cashier, [{"method": self.rng.choice(["cash", "card"]), "amount": inv.balance}]
                )

    def settle(self, visit, when, staff):
        from apps.billing import services as bill
        from apps.billing.models import Invoice

        cashier = staff["cashier"]
        with clock(when), acting(cashier):
            for inv in Invoice.objects.filter(patient=visit.patient, status="draft", branch=visit.branch):
                policy = bill.primary_policy(visit.patient)
                if policy is not None and inv.kind != "insurance":
                    bill.set_payer(inv, cashier, policy)
                    inv.refresh_from_db()
                if not inv.lines.exists():
                    continue
                bill.issue_invoice(inv, cashier)
                inv.refresh_from_db()
                due = inv.balance
                if due <= 0:
                    continue
                if self.rng.random() < 0.06:
                    continue  # left without paying; shows up in the aging report
                method = self.rng.choice(["cash", "cash", "card", "card", "card", "wallet", "transfer"])
                rows = [{"method": method, "amount": due, "reference": "" if method == "cash" else f"REF{inv.pk:06d}"}]
                if due > 300 and self.rng.random() < 0.2:
                    half = (due / 2).quantize(D("0.01"))
                    rows = [
                        {"method": "cash", "amount": half},
                        {"method": "card", "amount": due - half, "reference": f"POS{inv.pk:06d}"},
                    ]
                bill.record_payments(inv, cashier, rows)

    # ------------------------------------------------------------------ month end

    def close_month(self, day):
        from apps.assets import services as asvc
        from apps.billing import services as bill
        from apps.billing.models import Claim, InsuranceCompany
        from apps.hr import services as hr

        manager, accountant, hr_user = self.users["manager"], self.users["accountant"], self.users["hr"]
        first = day.replace(day=1)
        for b in self.branches.values():
            with clock(at(day, 22)), acting(accountant):
                asvc.run_depreciation(b, day.year, day.month, accountant)
            with clock(at(day + dt.timedelta(days=1), 9)), acting(accountant):
                for company in InsuranceCompany.objects.all():
                    try:
                        claim = bill.build_claim(company, b, first, day, accountant)
                    except ValidationError:
                        continue
                    if claim:
                        bill.submit_claim(claim, accountant)
            # Insurers answer the claim from two months back and pay it.
            for claim in Claim.objects.filter(
                branch=b, status="submitted", period_to__lt=first - dt.timedelta(days=20)
            ):
                with clock(at(day, 11)), acting(accountant):
                    lines = list(claim.lines.all())
                    decisions = {}
                    for line in self.rng.sample(lines, max(0, len(lines) // 20)):
                        decisions[line.pk] = (D(0), "خدمة غير مغطاة")
                    bill.record_claim_response(claim, accountant, decisions)
                    claim.refresh_from_db()
                    bill.record_claim_payment(claim, accountant, claim.approved_amount, reference=f"EFT-{claim.pk:05d}")
            with clock(at(day, 15)), acting(hr_user):
                run = hr.generate_payroll(b, day.year, day.month, hr_user)
            with clock(at(day, 17)), acting(manager):
                hr.approve_payroll(run, manager)
            with clock(at(day + dt.timedelta(days=1), 10)), acting(accountant):
                hr.pay_payroll(run, accountant, reference=f"WPS-{day:%Y%m}-{b.code}")
        with acting(self.users["storekeeper"]):
            self.buy_stock(day - dt.timedelta(days=3))
        if day.month % 2 == 0 and self.assets:
            self.maintenance(day)

    def maintenance(self, day):
        from apps.assets import services as asvc
        from apps.assets.models import MaintenanceTicket

        store = self.users["storekeeper"]
        asset = self.rng.choice(self.assets)
        with clock(at(day - dt.timedelta(days=10), 9)), acting(self.by_branch[asset.branch.code]["nurse"]):
            t = MaintenanceTicket.objects.create(
                asset=asset,
                branch=asset.branch,
                kind="corrective",
                priority="high",
                description="الجهاز يعطي رسالة خطأ عند التشغيل",
                takes_out_of_service=True,
                assigned_to="شركة الصيانة الطبية",
                reported_by=self.by_branch[asset.branch.code]["nurse"],
            )
            asvc.ticket_opened(t)
        with clock(at(day - dt.timedelta(days=9), 10)), acting(store):
            asvc.start_ticket(t, store)
        with clock(at(day - dt.timedelta(days=7), 14)), acting(store):
            asvc.complete_ticket(
                t,
                store,
                "تم استبدال القطعة التالفة واختبار الجهاز",
                cost=D(self.rng.randint(400, 2500)),
                paid_from="AP",
            )

    # ------------------------------------------------------------------ today and the next two weeks

    def simulate_today(self):
        from apps.appointments import services as appt_svc
        from apps.billing import services as bill

        now = timezone.now()
        for code in self.branches:
            cashier = self.by_branch[code]["cashier"]
            with clock(at(self.today, 8, 30)), acting(cashier):
                bill.open_shift(cashier, self.branches[code], D(500))
        for doc in self.doctors:
            staff = self.by_branch[doc.branch.code]
            for slot in self._slots(doc, self.today, busy=self.rng.randint(5, 10)):
                patient = self._pick_patient(doc.branch.code, doc)
                if patient is None:
                    continue
                with clock(min(slot, now) - dt.timedelta(hours=4)), acting(staff["reception"]):
                    try:
                        a = appt_svc.book_appointment(
                            patient=patient, doctor=doc, clinic=doc.clinic, start=slot, notify=False
                        )
                    except ValidationError:
                        continue
                if slot < now - dt.timedelta(minutes=40):
                    self.consult(a, slot, staff)
                elif slot < now + dt.timedelta(minutes=30):
                    with clock(min(slot, now) - dt.timedelta(minutes=5)), acting(staff["reception"]):
                        appt_svc.check_in(a)
        # The coming two weeks are partly booked.
        for offset in range(1, 15):
            day = self.today + dt.timedelta(days=offset)
            if day.weekday() == 4:
                continue
            for doc in self.doctors:
                for slot in self._slots(doc, day)[: self.rng.randint(1, 6)]:
                    patient = self._pick_patient(doc.branch.code, doc)
                    if patient is None:
                        continue
                    with clock(now), acting(self.by_branch[doc.branch.code]["reception"]):
                        try:
                            a = appt_svc.book_appointment(
                                patient=patient, doctor=doc, clinic=doc.clinic, start=slot, notify=False
                            )
                            if self.rng.random() < 0.4:
                                appt_svc.confirm(a)
                        except ValidationError:
                            pass
