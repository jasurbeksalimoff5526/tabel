import django_filters
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.viewsets import ModelViewSet

from accounts.permissions import IsManagerOrAdmin

from . import services
from .cache import cached_summary_response
from .models import EmployeeWorkHours, NormAdjustment, NormPeriod
from .selectors import (
    scope_employee_work_hours_queryset,
    scope_norm_adjustment_queryset,
    scope_norm_period_queryset,
)
from .serializers import (
    AutoAdjustmentInputSerializer,
    CalculateBatchInputSerializer,
    CalculateInputSerializer,
    CreateAutoAdjustmentInputSerializer,
    CreateManualAdjustmentInputSerializer,
    EmployeeWorkHoursSerializer,
    NormAdjustmentSerializer,
    NormPeriodSerializer,
    TransitionInputSerializer,
    call_service,
)
from .tasks import recalculate_work_hours_batch_task


class NormPeriodFilter(django_filters.FilterSet):
    class Meta:
        model = NormPeriod
        fields = ["employee", "department", "team", "scope", "period_start", "period_end"]


class EmployeeWorkHoursFilter(django_filters.FilterSet):
    department = django_filters.NumberFilter(field_name="employee__department_id")
    team = django_filters.NumberFilter(field_name="employee__team_id")

    class Meta:
        model = EmployeeWorkHours
        fields = ["employee", "department", "team", "status", "period_start", "period_end"]


class NormAdjustmentFilter(django_filters.FilterSet):
    employee = django_filters.NumberFilter(field_name="work_hours__employee_id")
    department = django_filters.NumberFilter(field_name="work_hours__employee__department_id")
    team = django_filters.NumberFilter(field_name="work_hours__employee__team_id")
    period_start = django_filters.DateFilter(field_name="work_hours__period_start")
    period_end = django_filters.DateFilter(field_name="work_hours__period_end")

    class Meta:
        model = NormAdjustment
        fields = ["employee", "department", "team", "status", "mode", "period_start", "period_end"]


class ManagerWriteViewSet(ModelViewSet):
    filter_backends = [DjangoFilterBackend]

    def get_permissions(self):
        if self.action in ("list", "retrieve"):
            return [IsAuthenticated()]
        return [IsManagerOrAdmin()]

    def perform_destroy(self, instance):
        call_service(self.delete_service, instance)

    def input_data(self, serializer_class, request):
        serializer = serializer_class(data=request.data)
        serializer.is_valid(raise_exception=True)
        return serializer.validated_data


class NormPeriodViewSet(ManagerWriteViewSet):
    serializer_class = NormPeriodSerializer
    filterset_class = NormPeriodFilter
    delete_service = staticmethod(services.delete_norm_period)

    def get_queryset(self):
        return scope_norm_period_queryset(self.request.user)


class EmployeeWorkHoursViewSet(ManagerWriteViewSet):
    serializer_class = EmployeeWorkHoursSerializer
    filterset_class = EmployeeWorkHoursFilter
    delete_service = staticmethod(services.delete_employee_work_hours)

    def get_queryset(self):
        return scope_employee_work_hours_queryset(self.request.user)

    def list(self, request, *args, **kwargs):
        build = super().list
        return cached_summary_response(request, "list", lambda: build(request, *args, **kwargs))

    def retrieve(self, request, *args, **kwargs):
        build = super().retrieve
        return cached_summary_response(request, "retrieve", lambda: build(request, *args, **kwargs))

    @action(detail=False, methods=["post"])
    def calculate(self, request):
        data = self.input_data(CalculateInputSerializer, request)
        summary = call_service(services.calculate_employee_work_hours, **data)
        return Response(self.get_serializer(summary).data, status=status.HTTP_200_OK)

    def batch(self, request):
        data = self.input_data(CalculateBatchInputSerializer, request)
        task = recalculate_work_hours_batch_task.delay(
            [employee.pk for employee in data["employees"]],
            data["period_start"].isoformat(), data["period_end"].isoformat(),
            str(data["min_retained_hours"]),
        )
        return Response({"task_id": task.id}, status=status.HTTP_202_ACCEPTED)

    @action(detail=False, methods=["post"], url_path="calculate-batch")
    def calculate_batch(self, request):
        return self.batch(request)

    @action(detail=False, methods=["post"], url_path="recalculate-batch")
    def recalculate_batch(self, request):
        return self.batch(request)

    @action(detail=True, methods=["post"])
    def recalculate(self, request, pk=None):
        summary = self.get_object()
        data = self.input_data(AutoAdjustmentInputSerializer, request)
        summary = call_service(services.recalculate_employee_work_hours, summary, **data)
        return Response(self.get_serializer(summary).data)

    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        self.input_data(TransitionInputSerializer, request)
        summary = call_service(
            services.approve_employee_work_hours, self.get_object(), approved_by=request.user
        )
        return Response(self.get_serializer(summary).data)

    @action(detail=True, methods=["post"])
    def lock(self, request, pk=None):
        self.input_data(TransitionInputSerializer, request)
        summary = call_service(
            services.lock_employee_work_hours, self.get_object(), locked_by=request.user
        )
        return Response(self.get_serializer(summary).data)


class NormAdjustmentViewSet(ManagerWriteViewSet):
    serializer_class = NormAdjustmentSerializer
    filterset_class = NormAdjustmentFilter
    delete_service = staticmethod(services.delete_norm_adjustment)

    def get_queryset(self):
        return scope_norm_adjustment_queryset(self.request.user)

    @action(detail=False, methods=["post"])
    def auto(self, request):
        data = self.input_data(CreateAutoAdjustmentInputSerializer, request)
        summary = data.pop("work_hours")
        adjustment = call_service(services.create_auto_norm_adjustment, summary, **data)
        return Response(self.get_serializer(adjustment).data, status=status.HTTP_201_CREATED)

    @action(detail=False, methods=["post"])
    def manual(self, request):
        data = self.input_data(CreateManualAdjustmentInputSerializer, request)
        summary = data.pop("work_hours")
        adjustment = call_service(services.set_manual_norm_adjustment, summary, **data)
        return Response(self.get_serializer(adjustment).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"])
    def apply(self, request, pk=None):
        self.input_data(TransitionInputSerializer, request)
        adjustment = call_service(
            services.apply_norm_adjustment, self.get_object(), applied_by=request.user
        )
        return Response(self.get_serializer(adjustment).data)
