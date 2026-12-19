from django.contrib import admin

from .models import Appointment, DoctorLeave, DoctorSchedule


@admin.register(Appointment)
class AppointmentAdmin(admin.ModelAdmin):
    list_display = ("number", "patient", "doctor", "clinic", "start", "status", "queue_number")
    list_filter = ("status", "kind", "branch", "clinic")
    search_fields = ("number", "patient__name_ar", "patient__mrn")
    raw_id_fields = ("patient",)


admin.site.register(DoctorSchedule, list_display=("doctor", "clinic", "weekday", "start_time", "end_time"))
admin.site.register(DoctorLeave, list_display=("doctor", "date_from", "date_to"))
