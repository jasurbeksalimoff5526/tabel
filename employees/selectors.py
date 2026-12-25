from accounts.models import User

from .models import Employee, Position


def get_position_queryset():
    return Position.objects.all()


def get_position_by_id(position_id):
    return get_position_queryset().get(pk=position_id)


def get_employee_queryset():
    return Employee.objects.select_related(
        "user", "department", "team", "position"
    )


def is_manager_or_admin(user):
    return bool(
        user
        and user.is_authenticated
        and (
            user.is_superuser
            or getattr(user, "role", None) in (User.Role.ADMIN, User.Role.MANAGER)
        )
    )


def scope_employees_queryset(user, queryset=None):
    qs = queryset if queryset is not None else get_employee_queryset()
    if is_manager_or_admin(user):
        return qs
    return qs.filter(user=user)


def get_employee_by_id(employee_id):
    return get_employee_queryset().get(pk=employee_id)
