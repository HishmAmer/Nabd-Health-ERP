from django.core.exceptions import ValidationError
from rest_framework import serializers, status
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.core.api.base import BranchScopedViewSet, make_viewset

from .. import services
from ..models import Appointment, DoctorLeave, DoctorSchedule


class AppointmentSerializer(serializers.ModelSerializer):
    class Meta:
        model = Appointment
        exclude = ["is_deleted", "deleted_at"]
        read_only_fields = [
            "number",
            "status",
            "queue_number",
            "checked_in_at",
            "called_at",
            "started_at",
            "finished_at",
            "branch",
            "reminder_24h_sent",
            "reminder_2h_sent",
        ]


class AppointmentViewSet(BranchScopedViewSet):
    queryset = Appointment.objects.select_related("patient", "doctor", "clinic")
    serializer_class = AppointmentSerializer
    filterset_fields = ["status", "doctor", "clinic", "patient", "kind"]
    search_fields = ["number", "patient__name_ar", "patient__mrn"]
    ordering = ["-start"]

    def create(self, request, *args, **kwargs):
        ser = self.get_serializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        try:
            appt = services.book_appointment(
                patient=d["patient"],
                doctor=d["doctor"],
                clinic=d["clinic"],
                start=d["start"],
                end=d.get("end"),
                source=d.get("source", "reception"),
                notes=d.get("notes", ""),
            )
        except ValidationError as exc:
            return Response({"detail": exc.messages[0]}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(appt).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"])
    def check_in(self, request, pk=None):
        try:
            appt = services.check_in(self.get_object())
        except ValidationError as exc:
            return Response({"detail": exc.messages[0]}, status=400)
        return Response(self.get_serializer(appt).data)

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        try:
            appt = services.cancel(self.get_object(), request.data.get("reason", ""))
        except ValidationError as exc:
            return Response({"detail": exc.messages[0]}, status=400)
        return Response(self.get_serializer(appt).data)


def register(router):
    router.register("appointments", AppointmentViewSet, basename="appointment")
    router.register(
        "doctor-schedules",
        make_viewset(DoctorSchedule, filters=["doctor", "clinic", "weekday"]),
        basename="doctorschedule",
    )
    router.register("doctor-leaves", make_viewset(DoctorLeave, filters=["doctor"]), basename="doctorleave")
