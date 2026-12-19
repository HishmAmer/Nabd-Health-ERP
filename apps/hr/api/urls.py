from apps.core.api.base import make_viewset

from ..models import Department, Employee, JobTitle


def register(router):
    router.register(
        "hr/employees",
        make_viewset(Employee, search=["name_ar", "number"], filters=["kind", "status", "department"]),
        basename="employee",
    )
    router.register("hr/departments", make_viewset(Department), basename="department")
    router.register("hr/job-titles", make_viewset(JobTitle), basename="jobtitle")
