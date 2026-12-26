from .models import CalendarDay, ShiftAssignment
from employees.selectors import is_manager_or_admin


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
