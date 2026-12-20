from django.urls import path

from . import views

app_name = "portal"
urlpatterns = [
    path("", views.home, name="home"),
    path("login/", views.login, name="login"),
    path("login/code/", views.verify, name="verify"),
    path("logout/", views.logout, name="logout"),
    path("appointments/", views.appointment_list, name="appointments"),
    path("appointments/<int:pk>/cancel/", views.appointment_cancel, name="appointment_cancel"),
    path("appointments/book/", views.book, name="book"),
    path("appointments/slots/", views.slots, name="slots"),
    path("results/", views.results, name="results"),
    path("results/lab/<int:pk>/", views.lab_pdf, name="lab_pdf"),
    path("results/imaging/<int:pk>/", views.rad_pdf, name="rad_pdf"),
    path("invoices/", views.invoice_list, name="invoices"),
    path("invoices/<int:pk>/", views.invoice_pdf, name="invoice_pdf"),
    path("prescriptions/", views.prescriptions, name="prescriptions"),
]
