from .models import CalendarDay, ShiftAssignment
from employees.selectors import is_manager_or_admin


def get_day_type(calendar_date):
    calendar_day = CalendarDay.objects.filter(
        date=calendar_date,
        is_active=True,
    ).only("day_type").first()
    if calendar_day is not None:
        return calendar_day.day_type
    if calendar_date.weekday() == 5:
        return CalendarDay.DayType.SATURDAY
    if calendar_date.weekday() == 6:
        return CalendarDay.DayType.SUNDAY
    return CalendarDay.DayType.WORKDAY


def get_shift_assignment_queryset():
    return ShiftAssignment.objects.select_related(
        "employee",
        "employee__user",
        "employee__department",
        "employee__team",
        "employee__position",
        "shift_type",
    )


def scope_shift_assignments_queryset(user, queryset=None):
    qs = queryset if queryset is not None else get_shift_assignment_queryset()
    if is_manager_or_admin(user):
        return qs
    return qs.filter(employee__user=user)


def get_shift_assignment_by_id(assignment_id):
    return get_shift_assignment_queryset().get(pk=assignment_id)
