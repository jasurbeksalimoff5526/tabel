from django.db import transaction

from .models import Employee


class EmployeeValidationError(ValueError):
    pass


def validate_employee_team(*, department, team):
    if team is not None and team.department_id != department.pk:
        raise EmployeeValidationError(
            "Employee team must belong to the employee's department."
        )


def validate_employee_dates(*, hire_date, termination_date):
    if (
        hire_date is not None
        and termination_date is not None
        and termination_date < hire_date
    ):
        raise EmployeeValidationError(
            "Termination date cannot be earlier than hire date."
        )


@transaction.atomic
def create_employee(
    *,
    user,
    employee_no,
    department,
    position,
    hire_date,
    team=None,
    work_regime=Employee.WorkRegime.SHIFT,
    termination_date=None,
    is_active=True,
):
    validate_employee_team(department=department, team=team)
    validate_employee_dates(hire_date=hire_date, termination_date=termination_date)
    return Employee.objects.create(
        user=user,
        employee_no=employee_no,
        department=department,
        team=team,
        position=position,
        work_regime=work_regime,
        hire_date=hire_date,
        termination_date=termination_date,
        is_active=is_active,
    )


@transaction.atomic
def update_employee(employee, **fields):
    department = fields.get("department", employee.department)
    team = fields.get("team", employee.team)
    hire_date = fields.get("hire_date", employee.hire_date)
    termination_date = fields.get("termination_date", employee.termination_date)
    validate_employee_team(department=department, team=team)
    validate_employee_dates(hire_date=hire_date, termination_date=termination_date)
    for field, value in fields.items():
        setattr(employee, field, value)
    employee.save()
    return employee
