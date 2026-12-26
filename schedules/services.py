from django.db import transaction

from shifts.services import get_effective_break_and_planned_hours

from .models import CalendarDay, ShiftAssignment


class ScheduleValidationError(ValueError):
    def __init__(self, message, field=None):
        super().__init__(message)
        self.field = field


@transaction.atomic
def create_calendar_day(
    *,
    date,
    day_type,
    name="",
    is_pre_holiday=False,
    is_active=True,
):
    return CalendarDay.objects.create(
        date=date,
        day_type=day_type,
        name=name,
        is_pre_holiday=is_pre_holiday,
        is_active=is_active,
    )


@transaction.atomic
def update_calendar_day(calendar_day, **fields):
    for field, value in fields.items():
        setattr(calendar_day, field, value)
    calendar_day.save()
    return calendar_day


def validate_assignment_window(*, employee, work_date):
    if employee is None or work_date is None:
        return
    if work_date < employee.hire_date:
        raise ScheduleValidationError(
            "Work date cannot be earlier than employee hire date.",
            field="work_date",
        )
    if employee.termination_date and work_date > employee.termination_date:
        raise ScheduleValidationError(
            "Work date cannot be later than employee termination date.",
            field="work_date",
        )


def validate_assignment_planned_hours(planned_hours):
    if planned_hours is not None and planned_hours < 0:
        raise ScheduleValidationError(
            "Planned hours cannot be negative.", field="planned_hours"
        )


def _resolve_planned_hours(*, employee, shift_type, planned_hours):
    if planned_hours is None:
        _, planned_hours = get_effective_break_and_planned_hours(
            shift_type, employee
        )
    return planned_hours


@transaction.atomic
def create_shift_assignment(
    *,
    employee,
    shift_type,
    work_date,
    planned_hours=None,
    status=ShiftAssignment.Status.PLANNED,
):
    validate_assignment_window(employee=employee, work_date=work_date)
    planned_hours = _resolve_planned_hours(
        employee=employee, shift_type=shift_type, planned_hours=planned_hours
    )
    validate_assignment_planned_hours(planned_hours)
    return ShiftAssignment.objects.create(
        employee=employee,
        shift_type=shift_type,
        work_date=work_date,
        planned_hours=planned_hours,
        status=status,
    )


@transaction.atomic
def update_shift_assignment(shift_assignment, **fields):
    employee = fields.get("employee", shift_assignment.employee)
    shift_type = fields.get("shift_type", shift_assignment.shift_type)
    work_date = fields.get("work_date", shift_assignment.work_date)
    validate_assignment_window(employee=employee, work_date=work_date)
    if "planned_hours" in fields:
        planned_hours = fields["planned_hours"]
    elif "shift_type" in fields or "employee" in fields:
        planned_hours = _resolve_planned_hours(
            employee=employee, shift_type=shift_type, planned_hours=None
        )
        fields["planned_hours"] = planned_hours
    else:
        planned_hours = shift_assignment.planned_hours
    validate_assignment_planned_hours(planned_hours)
    for field, value in fields.items():
        setattr(shift_assignment, field, value)
    shift_assignment.save()
    return shift_assignment


@transaction.atomic
def bulk_assign_shift_assignments(*, items):
    assignments = []
    created_count = 0
    updated_count = 0
    for item in items:
        employee = item["employee"]
        shift_type = item["shift_type"]
        work_date = item["work_date"]
        status = item.get("status") or ShiftAssignment.Status.PLANNED
        planned_hours = item.get("planned_hours")
        validate_assignment_window(employee=employee, work_date=work_date)
        planned_hours = _resolve_planned_hours(
            employee=employee,
            shift_type=shift_type,
            planned_hours=planned_hours,
        )
        validate_assignment_planned_hours(planned_hours)
        existing = (
            ShiftAssignment.objects.filter(
                employee=employee, work_date=work_date
            )
            .exclude(status=ShiftAssignment.Status.CANCELLED)
            .first()
        )
        if existing is None:
            existing = (
                ShiftAssignment.objects.filter(
                    employee=employee, work_date=work_date
                )
                .order_by("-id")
                .first()
            )
        if existing is not None:
            existing.shift_type = shift_type
            existing.planned_hours = planned_hours
            existing.status = status
            existing.save()
            assignments.append(existing)
            updated_count += 1
        else:
            assignment = ShiftAssignment.objects.create(
                employee=employee,
                shift_type=shift_type,
                work_date=work_date,
                planned_hours=planned_hours,
                status=status,
            )
            assignments.append(assignment)
            created_count += 1
    return assignments, created_count, updated_count
