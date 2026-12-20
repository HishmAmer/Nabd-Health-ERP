from rest_framework import permissions, viewsets
from rest_framework.response import Response

from .. import selectors as sel


class DashboardViewSet(viewsets.ViewSet):
    """Headline figures for the dashboard, for the current and the previous period of the same length."""

    permission_classes = [permissions.IsAuthenticated]

    def list(self, request):
        period = request.query_params.get("period")
        period = period if period in sel.PERIODS else "month"
        (start, end), (pstart, pend) = sel.period_bounds(period)
        branch, user = request.branch, request.user
        figures = {}

        def add(perm, key, fn):
            if user.has_perm(perm):
                figures[key] = {"current": fn(start, end), "previous": fn(pstart, pend)}

        add("reports.view_financial_reports", "revenue", lambda s, e: sel.revenue(branch, s, e))
        add("reports.view_financial_reports", "collections", lambda s, e: sel.collections(branch, s, e))
        add("emr.view_visit", "visits", lambda s, e: sel.visits(branch, s, e).count())
        add("patients.view_patient", "new_patients", lambda s, e: sel.new_patients(branch, s, e).count())
        add("appointments.view_appointment", "appointments", lambda s, e: sel.appointment_stats(branch, s, e))
        return Response({"period": period, "from": start, "to": end, "figures": figures})


def register(router):
    router.register("reports/dashboard", DashboardViewSet, basename="dashboard")
