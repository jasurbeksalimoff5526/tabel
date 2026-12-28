from django.http import HttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework.decorators import action
from rest_framework.generics import get_object_or_404
from rest_framework.negotiation import DefaultContentNegotiation
from rest_framework.permissions import IsAuthenticated
from rest_framework.renderers import JSONRenderer
from rest_framework.response import Response
from rest_framework.viewsets import GenericViewSet

from accounts.permissions import IsManagerOrAdmin
from employees.selectors import is_manager_or_admin, scope_employees_queryset

from . import services
from .exporters import XLSX_CONTENT_TYPE, export_tabel_workbook
from .selectors import get_report_employees
from .serializers import (
    DepartmentSummarySerializer,
    EmployeeReportSerializer,
    ReportPeriodSerializer,
    ReportQuerySerializer,
    TabelMatrixSerializer,
    TeamSummarySerializer,
)


class DownloadContentNegotiation(DefaultContentNegotiation):
    """Accept any ``Accept`` header: files bypass renderers, errors stay JSON."""

    def select_renderer(self, request, renderers, format_suffix=None):
        return renderers[0], renderers[0].media_type


class ReportViewSet(GenericViewSet):
    """Read-only reports, always built from live, role-scoped data."""

    filter_backends = []

    def get_permissions(self):
        if self.action in ("departments", "teams"):
            return [IsManagerOrAdmin()]
        return [IsAuthenticated()]

    def query(self, serializer_class=ReportQuerySerializer):
        serializer = serializer_class(data=self.request.query_params)
        serializer.is_valid(raise_exception=True)
        return serializer.validated_data

    def build_matrix(self, query):
        return services.build_tabel_matrix(
            get_report_employees(self.request.user, **query),
            period_start=query["period_start"],
            period_end=query["period_end"],
        )

    @extend_schema(
        parameters=[ReportQuerySerializer], responses=TabelMatrixSerializer
    )
    @action(detail=False, methods=["get"])
    def tabel(self, request):
        query = self.query()
        page = self.paginate_queryset(get_report_employees(request.user, **query))
        matrix = services.build_tabel_matrix(
            page, period_start=query["period_start"], period_end=query["period_end"]
        )
        envelope = self.get_paginated_response(matrix.pop("rows")).data
        return Response(TabelMatrixSerializer({**matrix, **envelope}).data)

    @extend_schema(
        parameters=[ReportPeriodSerializer], responses=EmployeeReportSerializer
    )
    @action(
        detail=False, methods=["get"], url_path=r"employees/(?P<employee_id>[0-9]+)"
    )
    def employee(self, request, employee_id: int = None):
        query = self.query(ReportPeriodSerializer)
        employee = get_object_or_404(
            scope_employees_queryset(request.user), pk=employee_id
        )
        report = services.build_employee_report(employee, **query)
        return Response(EmployeeReportSerializer(report).data)

    @extend_schema(
        parameters=[ReportQuerySerializer], responses=DepartmentSummarySerializer
    )
    @action(detail=False, methods=["get"])
    def departments(self, request):
        summary = services.summarize_departments(self.build_matrix(self.query()))
        return Response(DepartmentSummarySerializer(summary).data)

    @extend_schema(parameters=[ReportQuerySerializer], responses=TeamSummarySerializer)
    @action(detail=False, methods=["get"])
    def teams(self, request):
        summary = services.summarize_teams(self.build_matrix(self.query()))
        return Response(TeamSummarySerializer(summary).data)

    @extend_schema(
        parameters=[ReportQuerySerializer],
        responses={(200, XLSX_CONTENT_TYPE): OpenApiTypes.BINARY},
    )
    @action(
        detail=False,
        methods=["get"],
        url_path="tabel/export",
        renderer_classes=[JSONRenderer],
        content_negotiation_class=DownloadContentNegotiation,
    )
    def export(self, request):
        query = self.query()
        content = export_tabel_workbook(
            self.build_matrix(query),
            department=query.get("department"),
            team=query.get("team"),
            include_summaries=is_manager_or_admin(request.user),
        )
        response = HttpResponse(content, content_type=XLSX_CONTENT_TYPE)
        response["Content-Disposition"] = (
            f'attachment; filename="tabel_{query["period_start"]}_{query["period_end"]}.xlsx"'
        )
        return response
