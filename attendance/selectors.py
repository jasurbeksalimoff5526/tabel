from employees.selectors import is_manager_or_admin

from .models import AbsenceRecord, AttendanceDaySegment, AttendanceRecord


def get_attendance_queryset():
    return (
        AttendanceRecord.objects.select_related(
            "employee",
            "employee__user",
            "employee__department",
            "employee__team",
            "employee__position",
            "shift_assignment",
            "supersedes",
            "shift_type",
        ).prefetch_related("day_segments")
    )


def scope_attendance_queryset(user, queryset=None):
    queryset = queryset if queryset is not None else get_attendance_queryset()
    if is_manager_or_admin(user):
        return queryset
    return queryset.filter(employee__user=user)


def get_absence_queryset():
    return AbsenceRecord.objects.select_related(
        "employee",
        "employee__user",
        "employee__department",
        "employee__team",
        "employee__position",
        "approved_by",
    )


def scope_absence_queryset(user, queryset=None):
    queryset = queryset if queryset is not None else get_absence_queryset()
    if is_manager_or_admin(user):
        return queryset
    return queryset.filter(employee__user=user)


def get_employee_segments_for_period(employee, date_from, date_to):
    return AttendanceDaySegment.objects.filter(
        attendance_record__employee=employee,
        attendance_record__status=AttendanceRecord.Status.APPROVED,
        segment_date__range=(date_from, date_to),
    ).exclude(
        attendance_record__superseded_by__status__in=[
            AttendanceRecord.Status.APPROVED, AttendanceRecord.Status.LOCKED,
        ],
    ).select_related(
        "attendance_record",
        "attendance_record__shift_type",
    )


def get_employee_absences_for_period(employee, date_from, date_to):
    return get_absence_queryset().filter(
        employee=employee,
        start_date__lte=date_to,
        end_date__gte=date_from,
    )
