from django.db.models import Q

from employees.selectors import is_manager_or_admin

from .models import EmployeeWorkHours, NormAdjustment, NormAdjustmentLine, NormPeriod


def get_norm_period_queryset():
    return NormPeriod.objects.select_related("department", "team", "employee")


def scope_norm_period_queryset(user, queryset=None):
    queryset = queryset if queryset is not None else get_norm_period_queryset()
    if is_manager_or_admin(user):
        return queryset
    employee = getattr(user, "employee_profile", None)
    if employee is None:
        return queryset.none()
    return queryset.filter(
        Q(scope=NormPeriod.Scope.GLOBAL)
        | Q(scope=NormPeriod.Scope.DEPARTMENT, department=employee.department)
        | Q(scope=NormPeriod.Scope.TEAM, team=employee.team)
        | Q(scope=NormPeriod.Scope.EMPLOYEE, employee=employee)
    )


def get_employee_work_hours_queryset():
    return EmployeeWorkHours.objects.select_related(
        "employee",
        "employee__user",
        "employee__department",
        "employee__team",
        "effective_norm_period",
        "approved_by",
        "locked_by",
    ).prefetch_related("norm_adjustment__lines")


def scope_employee_work_hours_queryset(user, queryset=None):
    queryset = (
        queryset if queryset is not None else get_employee_work_hours_queryset()
    )
    if is_manager_or_admin(user):
        return queryset
    return queryset.filter(employee__user=user)


def get_norm_adjustment_queryset():
    return NormAdjustment.objects.select_related(
        "work_hours",
        "work_hours__employee",
        "work_hours__employee__user",
        "applied_by",
    ).prefetch_related("lines").order_by("-created_at", "-id")


def scope_norm_adjustment_queryset(user, queryset=None):
    queryset = queryset if queryset is not None else get_norm_adjustment_queryset()
    if is_manager_or_admin(user):
        return queryset
    return queryset.filter(work_hours__employee__user=user)


def get_norm_adjustment_line_queryset():
    return NormAdjustmentLine.objects.select_related(
        "adjustment",
        "adjustment__work_hours",
        "adjustment__work_hours__employee",
        "attendance_segment",
        "attendance_segment__attendance_record",
    )


def scope_norm_adjustment_line_queryset(user, queryset=None):
    queryset = (
        queryset if queryset is not None else get_norm_adjustment_line_queryset()
    )
    if is_manager_or_admin(user):
        return queryset
    return queryset.filter(adjustment__work_hours__employee__user=user)


def get_employee_work_hours_for_period(employee, period_start, period_end):
    return get_employee_work_hours_queryset().get(
        employee=employee,
        period_start=period_start,
        period_end=period_end,
    )


def get_employee_work_hours_for_period_queryset(period_start, period_end):
    return get_employee_work_hours_queryset().filter(
        period_start=period_start,
        period_end=period_end,
    )
