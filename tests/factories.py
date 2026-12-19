import factory
from factory.django import DjangoModelFactory


class BranchFactory(DjangoModelFactory):
    class Meta:
        model = "core.Branch"
        django_get_or_create = ("code",)

    code = factory.Sequence(lambda n: f"BR{n}")
    name_ar = factory.Sequence(lambda n: f"فرع {n}")
    name_en = factory.Sequence(lambda n: f"Branch {n}")


class SpecialtyFactory(DjangoModelFactory):
    class Meta:
        model = "core.Specialty"
        django_get_or_create = ("code",)

    code = "internal"
    name_ar = "باطنة"
    name_en = "Internal medicine"


class ClinicFactory(DjangoModelFactory):
    class Meta:
        model = "core.Clinic"

    branch = factory.SubFactory(BranchFactory)
    code = factory.Sequence(lambda n: f"C{n}")
    name_ar = factory.Sequence(lambda n: f"عيادة {n}")
    specialty = factory.SubFactory(SpecialtyFactory)


class PatientFactory(DjangoModelFactory):
    class Meta:
        model = "patients.Patient"

    name_ar = factory.Sequence(lambda n: f"مريض رقم {n}")
    name_en = factory.Sequence(lambda n: f"Patient {n}")
    date_of_birth = factory.Faker("date_of_birth", minimum_age=1, maximum_age=90)
    gender = "M"
    mobile = factory.Sequence(lambda n: f"0550{n:06d}")
    national_id = factory.Sequence(lambda n: f"10{n:08d}")


class DoctorFactory(DjangoModelFactory):
    class Meta:
        model = "hr.Doctor"

    branch = factory.SubFactory(BranchFactory)
    name_ar = factory.Sequence(lambda n: f"طبيب {n}")
    kind = "doctor"
    specialty = factory.SubFactory(SpecialtyFactory)
    consultation_fee = 200


class ScheduleFactory(DjangoModelFactory):
    class Meta:
        model = "appointments.DoctorSchedule"

    doctor = factory.SubFactory(DoctorFactory)
    clinic = factory.SubFactory(ClinicFactory)
    branch = factory.LazyAttribute(lambda o: o.clinic.branch)
    weekday = 0
    start_time = "08:00"
    end_time = "20:00"
    slot_minutes = 15
