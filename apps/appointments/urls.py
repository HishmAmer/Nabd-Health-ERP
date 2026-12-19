from django.urls import path

from apps.core.crud import crud_urls

from . import views

app_name = "appointments"
urlpatterns = [
    path("", views.calendar, name="calendar"),
    path("events/", views.events, name="events"),
    path("book/", views.book, name="book"),
    path("slots/", views.slots, name="slots"),
    path("doctor-clinics/", views.doctor_clinics, name="doctor_clinics"),
    path("queue/", views.queue, name="queue"),
    path("queue/board/", views.queue_board, name="queue_board"),
    path("display/<str:branch_code>/", views.queue_display, name="display"),
    path("appointment/<int:pk>/move/", views.move, name="move"),
    *crud_urls(views.AppointmentCrud, views.ScheduleCrud, views.LeaveCrud),
    path("appointment/<int:pk>/<str:name>/", views.action, name="action"),
]
