import django_filters
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.viewsets import ModelViewSet

from accounts.permissions import IsAdminRole, IsManagerOrAdmin

from .models import CalendarDay, ShiftAssignment
from .selectors import (
    get_calendar_day_queryset,
    get_shift_assignment_queryset,
    scope_shift_assignments_queryset,
)
from .serializers import (
    BulkShiftAssignmentSerializer,
    CalendarDaySerializer,
    ShiftAssignmentSerializer,
)
from .services import ScheduleValidationError, bulk_assign_shift_assignments


class CalendarDayFilter(django_filters.FilterSet):
    date_from = django_filters.DateFilter(field_name="date", lookup_expr="gte")
    date_to = django_filters.DateFilter(field_name="date", lookup_expr="lte")

    class Meta:
        model = CalendarDay
        fields = ["day_type", "is_active", "date_from", "date_to"]


class ShiftAssignmentFilter(django_filters.FilterSet):
    department = django_filters.NumberFilter(
        field_name="employee__department_id"
    )
    team = django_filters.NumberFilter(field_name="employee__team_id")
    date_from = django_filters.DateFilter(field_name="work_date", lookup_expr="gte")
    date_to = django_filters.DateFilter(field_name="work_date", lookup_expr="lte")

    class Meta:
        model = ShiftAssignment
        fields = [
            "employee",
            "department",
            "team",
            "shift_type",
            "status",
            "date_from",
            "date_to",
        ]


class CalendarDayViewSet(ModelViewSet):
    serializer_class = CalendarDaySerializer
    filter_backends = [DjangoFilterBackend]
    filterset_class = CalendarDayFilter

    def get_permissions(self):
        if self.action in ("list", "retrieve"):
            return [IsAuthenticated()]
        return [IsAdminRole()]

    def get_queryset(self):
        return get_calendar_day_queryset()


class ShiftAssignmentViewSet(ModelViewSet):
    serializer_class = ShiftAssignmentSerializer
    filter_backends = [DjangoFilterBackend]
    filterset_class = ShiftAssignmentFilter

    def get_permissions(self):
        if self.action in ("list", "retrieve"):
            return [IsAuthenticated()]
        return [IsManagerOrAdmin()]

    def get_queryset(self):
        return scope_shift_assignments_queryset(
            self.request.user, queryset=get_shift_assignment_queryset()
        )

    @action(detail=False, methods=["post"], url_path="bulk-assign")
    def bulk_assign(self, request):
        data = request.data
        if isinstance(data, list):
            data = {"assignments": data}
        elif isinstance(data, dict) and "items" in data and "assignments" not in data:
            data = {"assignments": data["items"]}
        serializer = BulkShiftAssignmentSerializer(data=data)
        serializer.is_valid(raise_exception=True)
        try:
            assignments, created, updated = bulk_assign_shift_assignments(
                items=serializer.validated_data["assignments"]
            )
        except ScheduleValidationError as exc:
            raise ValidationError(
                {exc.field or "non_field_errors": [str(exc)]}
            )
        return Response(
            {
                "created": created,
                "updated": updated,
                "assignments": ShiftAssignmentSerializer(
                    assignments, many=True
                ).data,
            },
            status=status.HTTP_201_CREATED,
        )
