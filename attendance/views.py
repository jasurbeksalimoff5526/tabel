import django_filters
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.viewsets import ModelViewSet

from accounts.permissions import IsManagerOrAdmin

from .models import AbsenceRecord, AttendanceRecord
from .selectors import scope_absence_queryset, scope_attendance_queryset
from .serializers import (
    AbsenceRecordSerializer,
    AttendanceRecordSerializer,
    as_serializer_error,
)
from .services import (
    AttendanceValidationError,
    approve_absence,
    cancel_absence,
    correct_attendance,
    delete_absence,
    delete_attendance,
    reject_absence,
)


class AttendanceFilter(django_filters.FilterSet):
    department = django_filters.NumberFilter(field_name="employee__department_id")
    team = django_filters.NumberFilter(field_name="employee__team_id")
    date_from = django_filters.DateFilter(field_name="work_date", lookup_expr="gte")
    date_to = django_filters.DateFilter(field_name="work_date", lookup_expr="lte")

    class Meta:
        model = AttendanceRecord
        fields = [
            "employee", "department", "team", "shift_type", "status",
            "date_from", "date_to",
        ]


class AbsenceFilter(django_filters.FilterSet):
    department = django_filters.NumberFilter(field_name="employee__department_id")
    date_from = django_filters.DateFilter(field_name="end_date", lookup_expr="gte")
    date_to = django_filters.DateFilter(field_name="start_date", lookup_expr="lte")

    class Meta:
        model = AbsenceRecord
        fields = [
            "employee", "department", "absence_type", "status", "date_from", "date_to",
        ]


class ManagerWriteViewSet(ModelViewSet):
    filter_backends = [DjangoFilterBackend]

    def get_permissions(self):
        if self.action in ("list", "retrieve"):
            return [IsAuthenticated()]
        return [IsManagerOrAdmin()]


class AttendanceRecordViewSet(ManagerWriteViewSet):
    serializer_class = AttendanceRecordSerializer
    filterset_class = AttendanceFilter

    def get_queryset(self):
        return scope_attendance_queryset(self.request.user)

    def perform_destroy(self, instance):
        try:
            delete_attendance(instance)
        except AttendanceValidationError as exc:
            raise as_serializer_error(exc) from exc

    @action(detail=True, methods=["post"])
    def correct(self, request, pk=None):
        original = self.get_object()
        serializer = self.get_serializer(original, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        try:
            correction = correct_attendance(original, **serializer.validated_data)
        except AttendanceValidationError as exc:
            raise as_serializer_error(exc) from exc
        return Response(self.get_serializer(correction).data, status=status.HTTP_201_CREATED)


class AbsenceRecordViewSet(ManagerWriteViewSet):
    serializer_class = AbsenceRecordSerializer
    filterset_class = AbsenceFilter

    def get_queryset(self):
        return scope_absence_queryset(self.request.user)

    def perform_destroy(self, instance):
        try:
            delete_absence(instance)
        except AttendanceValidationError as exc:
            raise as_serializer_error(exc) from exc

    def transition(self, operation, **kwargs):
        instance = self.get_object()
        try:
            instance = operation(instance, **kwargs)
        except AttendanceValidationError as exc:
            raise as_serializer_error(exc) from exc
        return Response(self.get_serializer(instance).data, status=status.HTTP_200_OK)

    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        return self.transition(approve_absence, approved_by=request.user)

    @action(detail=True, methods=["post"])
    def reject(self, request, pk=None):
        return self.transition(reject_absence)

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        return self.transition(cancel_absence)
