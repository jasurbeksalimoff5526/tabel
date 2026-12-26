from datetime import date, datetime, timedelta
from decimal import Decimal

from django.db import transaction

from .models import ShiftType


class ShiftTypeValidationError(ValueError):
    def __init__(self, message, field=None):
        super().__init__(message)
        self.field = field


def compute_gross_hours(start_time, end_time, crosses_midnight):
    if start_time is None or end_time is None:
        return Decimal("0.00")
    base_date = date(2000, 1, 1)
    start = datetime.combine(base_date, start_time)
    end_day = base_date + timedelta(days=1) if crosses_midnight else base_date
    end = datetime.combine(end_day, end_time)
    delta = end - start
    total_seconds = Decimal(delta.days * 86400 + delta.seconds)
    return (total_seconds / Decimal(3600)).quantize(Decimal("0.01"))


def validate_shift_type_times(start_time, end_time, crosses_midnight):
    if start_time is None or end_time is None:
        return
    if end_time <= start_time and not crosses_midnight:
        raise ShiftTypeValidationError(
            "End time is at or before start time; crosses_midnight must be True.",
            field="crosses_midnight",
        )
    if end_time > start_time and crosses_midnight:
        raise ShiftTypeValidationError(
            "End time is after start time; crosses_midnight must be False.",
            field="crosses_midnight",
        )


def validate_shift_type_hours(
    *, start_time, end_time, crosses_midnight, planned_hours, default_break_hours
):
    if planned_hours is not None and planned_hours < 0:
        raise ShiftTypeValidationError(
            "Planned hours cannot be negative.", field="planned_hours"
        )
    if default_break_hours is not None and default_break_hours < 0:
        raise ShiftTypeValidationError(
            "Default break hours cannot be negative.", field="default_break_hours"
        )
    validate_shift_type_times(start_time, end_time, crosses_midnight)
    gross_hours = compute_gross_hours(start_time, end_time, crosses_midnight)
    if default_break_hours is not None and default_break_hours > gross_hours:
        raise ShiftTypeValidationError(
            "Default break hours cannot exceed gross shift duration.",
            field="default_break_hours",
        )
    if planned_hours is not None and planned_hours > gross_hours:
        raise ShiftTypeValidationError(
            "Planned hours cannot exceed gross shift duration.",
            field="planned_hours",
        )
    return gross_hours


def validate_shift_type(
    *,
    start_time,
    end_time,
    crosses_midnight,
    planned_hours,
    default_break_hours,
):
    return validate_shift_type_hours(
        start_time=start_time,
        end_time=end_time,
        crosses_midnight=crosses_midnight,
        planned_hours=planned_hours,
        default_break_hours=default_break_hours,
    )


@transaction.atomic
def create_shift_type(
    *,
    name,
    kind,
    start_time,
    end_time,
    planned_hours,
    crosses_midnight=False,
    code=None,
    default_break_hours=Decimal("0.00"),
    is_active=True,
):
    validate_shift_type(
        start_time=start_time,
        end_time=end_time,
        crosses_midnight=crosses_midnight,
        planned_hours=planned_hours,
        default_break_hours=default_break_hours,
    )
    return ShiftType.objects.create(
        name=name,
        code=code or None,
        kind=kind,
        start_time=start_time,
        end_time=end_time,
        crosses_midnight=crosses_midnight,
        planned_hours=planned_hours,
        default_break_hours=default_break_hours,
        is_active=is_active,
    )


@transaction.atomic
def update_shift_type(shift_type, **fields):
    start_time = fields.get("start_time", shift_type.start_time)
    end_time = fields.get("end_time", shift_type.end_time)
    crosses_midnight = fields.get("crosses_midnight", shift_type.crosses_midnight)
    planned_hours = fields.get("planned_hours", shift_type.planned_hours)
    default_break_hours = fields.get(
        "default_break_hours", shift_type.default_break_hours
    )
    validate_shift_type(
        start_time=start_time,
        end_time=end_time,
        crosses_midnight=crosses_midnight,
        planned_hours=planned_hours,
        default_break_hours=default_break_hours,
    )
    if "code" in fields:
        fields["code"] = fields["code"] or None
    for field, value in fields.items():
        setattr(shift_type, field, value)
    shift_type.save()
    return shift_type


def get_effective_break_and_planned_hours(shift_type, employee):
    gross_hours = compute_gross_hours(
        shift_type.start_time,
        shift_type.end_time,
        shift_type.crosses_midnight,
    )
    if employee.position.meal_break_exempt:
        return Decimal("0.00"), gross_hours
    break_hours = shift_type.default_break_hours
    return break_hours, gross_hours - break_hours
