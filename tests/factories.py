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
