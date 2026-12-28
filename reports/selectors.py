from collections import defaultdict
from datetime import timedelta

from django.db.models import F, Q

from attendance.models import AbsenceRecord
from attendance.selectors import (
    get_employee_absences_for_period,
    get_employee_segments_for_period,
)
from employees.selectors import scope_employees_queryset
from schedules.models import CalendarDay
from schedules.selectors import get_calendar_day_queryset
from work_hours.selectors import get_employee_work_hours_for_period_queryset


SEGMENT_FIELDS = {
    "total": "worked_hours",
    "day": "day_hours",
    "evening": "evening_hours",
    "night": "night_hours",
    "holiday": "holiday_hours",
}


def get_report_employees(
    user, *, period_start, period_end, department=None, team=None, employee=None
):
    """Role-scoped employees whose employment overlaps the period."""
    queryset = scope_employees_queryset(user).filter(
        Q(termination_date__isnull=True) | Q(termination_date__gte=period_start),
        hire_date__lte=period_end,
    )
    if department is not None:
        queryset = queryset.filter(department=department)
    if team is not None:
        queryset = queryset.filter(team=team)
    if employee is not None:
        queryset = queryset.filter(pk=employee.pk)
    return queryset.order_by(
        "department__name",
        "department_id",
        F("team__name").asc(nulls_last=True),
        "team_id",
        "employee_no",
    )


def get_calendar_days(period_start, period_end):
    """Bulk counterpart of ``schedules.selectors.get_day_type`` (one query)."""
    day_types = dict(
        get_calendar_day_queryset()
        .filter(is_active=True, date__range=(period_start, period_end))
        .values_list("date", "day_type")
    )
    weekend = {5: CalendarDay.DayType.SATURDAY, 6: CalendarDay.DayType.SUNDAY}
    dates = (
        period_start + timedelta(days=offset)
        for offset in range((period_end - period_start).days + 1)
    )
    return [
        {
            "date": day,
            "day_type": str(
                day_types.get(day)
                or weekend.get(day.weekday(), CalendarDay.DayType.WORKDAY)
            ),
        }
        for day in dates
    ]


# The per-employee attendance selectors own the "which rows count" rules. Passing
# the row's own employee column as the employee turns them into bulk selectors, so
# those rules are reused as they are and each source costs a single query.


def get_segments_by_employee(employees, period_start, period_end):
    segments = defaultdict(list)
    rows = (
        get_employee_segments_for_period(
            F("attendance_record__employee_id"), period_start, period_end
        )
        .filter(attendance_record__employee__in=employees)
        .values(
            "segment_date",
            *SEGMENT_FIELDS.values(),
            employee_id=F("attendance_record__employee_id"),
        )
    )
    for row in rows:
        segments[row["employee_id"]].append(row)
    return segments


def get_approved_absences_by_employee(employees, period_start, period_end):
    absences = defaultdict(list)
    rows = (
        get_employee_absences_for_period(F("employee_id"), period_start, period_end)
        .filter(employee__in=employees, status=AbsenceRecord.Status.APPROVED)
        .values("employee_id", "absence_type", "start_date", "end_date")
    )
    for row in rows:
        absences[row["employee_id"]].append(row)
    return absences


def get_work_hours_by_employee(employees, period_start, period_end):
    """Exact-period summaries with their adjustment and lines prefetched."""
    return {
        summary.employee_id: summary
        for summary in get_employee_work_hours_for_period_queryset(
            period_start, period_end
        ).filter(employee__in=employees)
    }
