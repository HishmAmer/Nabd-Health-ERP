from django.urls import path

from apps.core.crud import crud_urls

from . import views

app_name = "hr"
urlpatterns = [
    path("", views.home, name="home"),
    path("me/", views.me, name="me"),
    path("attendance/import/", views.attendance_import, name="attendance_import"),
    path("attendance/close-day/", views.attendance_close, name="attendance_close"),
    path("leaverequest/<int:pk>/decide/", views.leave_decide, name="leave_decide"),
    path("leaverequest/<int:pk>/cancel/", views.leave_cancel, name="leave_cancel"),
    path("payroll/new/", views.payroll_generate, name="payroll_generate"),
    path("payroll/<int:pk>/<str:action>/", views.payroll_action, name="payroll_action"),
    path("payroll/<int:pk>/export/<str:kind>/", views.payroll_export, name="payroll_export"),
    path("payslip/<int:pk>/adjust/", views.payslip_adjust, name="payslip_adjust"),
    path("payslip/<int:pk>/pdf/", views.payslip_pdf, name="payslip_pdf"),
    path("commissions/due/", views.commissions_summary, name="commissions_due"),
    *crud_urls(
        views.EmployeeCrud,
        views.DepartmentCrud,
        views.JobTitleCrud,
        views.ShiftCrud,
        views.AssignmentCrud,
        views.HolidayCrud,
        views.AttendanceCrud,
        views.LeaveTypeCrud,
        views.LeaveCrud,
        views.CommissionRuleCrud,
        views.CommissionCrud,
        views.PayrollCrud,
        views.PayslipCrud,
    ),
]
