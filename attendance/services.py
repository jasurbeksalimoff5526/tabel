from datetime import datetime, time, timedelta
from decimal import Decimal, ROUND_HALF_UP
from zoneinfo import ZoneInfo

from django.db import transaction
from django.db.models import Q

from schedules.selectors import get_day_type

from .models import AbsenceRecord, AttendanceDaySegment, AttendanceRecord


TASHKENT_TZ = ZoneInfo("Asia/Tashkent")
HOUR_QUANTUM = Decimal("0.01")
ZERO_HOURS = Decimal("0.00")


class AttendanceValidationError(ValueError):
    def __init__(self, message, field=None):
        super().__init__(message)
        self.field = field


def _hours(value):
    return Decimal(value).quantize(HOUR_QUANTUM, rounding=ROUND_HALF_UP)


def _zeroed_calculation():
    return {
        "break_hours": ZERO_HOURS,
        "worked_hours": ZERO_HOURS,
        "day_hours": ZERO_HOURS,
        "evening_hours": ZERO_HOURS,
        "night_hours": ZERO_HOURS,
        "holiday_hours": ZERO_HOURS,
        "segments": [],
    }


def _to_tashkent(value, field):
    if value is None or value.tzinfo is None or value.utcoffset() is None:
        raise AttendanceValidationError(
            "Datetime must be timezone-aware.", field=field
        )
    return value.astimezone(TASHKENT_TZ)


def _duration_hours(start_dt, end_dt):
    delta = end_dt - start_dt
    seconds = Decimal(delta.days * 86400 + delta.seconds)
    return _hours(seconds / Decimal(3600))


def split_interval_by_midnight(start_dt, end_dt):
    """Return Asia/Tashkent-local slices bounded by local midnight."""
    local_start = _to_tashkent(start_dt, "check_in")
    local_end = _to_tashkent(end_dt, "check_out")
    if local_end <= local_start:
        raise AttendanceValidationError(
            "Check-out must be later than check-in.", field="check_out"
        )

    segments = []
    segment_start = local_start
    while segment_start < local_end:
        next_midnight = datetime.combine(
            segment_start.date() + timedelta(days=1),
            time.min,
            tzinfo=TASHKENT_TZ,
        )
        segment_end = min(next_midnight, local_end)
        segments.append((segment_start.date(), segment_start, segment_end))
        segment_start = segment_end
    return segments


def _overlap_hours(segment_start, segment_end, window_start, window_end):
    window_start_dt = datetime.combine(
        segment_start.date(), window_start, tzinfo=TASHKENT_TZ
    )
    window_end_dt = datetime.combine(
        segment_start.date(), window_end, tzinfo=TASHKENT_TZ
    )
    overlap_start = max(segment_start, window_start_dt)
    overlap_end = min(segment_end, window_end_dt)
    if overlap_end <= overlap_start:
        return ZERO_HOURS
    return _duration_hours(overlap_start, overlap_end)


def _raw_segment_hours(segment_date, segment_start, segment_end):
    day_hours = _overlap_hours(segment_start, segment_end, time(6), time(20))
    evening_hours = _overlap_hours(segment_start, segment_end, time(20), time(22))
    night_hours = _overlap_hours(segment_start, segment_end, time(0), time(6))
    night_hours += _overlap_hours(segment_start, segment_end, time(22), time.max)
    night_hours = _hours(night_hours)
    return {
        "segment_date": segment_date,
        "segment_start": segment_start,
        "worked_hours": _hours(day_hours + evening_hours + night_hours),
        "day_hours": day_hours,
        "evening_hours": evening_hours,
        "night_hours": night_hours,
    }


def _deduct_break(segment_values, break_hours, shift_kind):
    remaining = break_hours
    candidates = []
    if shift_kind == "NIGHT":
        after_midnight_night = [
            index
            for index, segment in enumerate(segment_values)
            if segment["night_hours"] > ZERO_HOURS
            and segment["segment_start"].time() < time(6)
        ]
        candidates.extend((index, "night_hours") for index in after_midnight_night)
        candidates.extend(
            (index, "night_hours")
            for index, segment in enumerate(segment_values)
            if index not in after_midnight_night
            and segment["night_hours"] > ZERO_HOURS
        )
        candidates.extend(
            (index, field)
            for field in ("day_hours", "evening_hours")
            for index, segment in enumerate(segment_values)
            if segment[field] > ZERO_HOURS
        )
    else:
        candidates.extend(
            (index, field)
            for field in ("day_hours", "evening_hours", "night_hours")
            for index, segment in enumerate(segment_values)
            if segment[field] > ZERO_HOURS
        )

    for index, field in candidates:
        if remaining <= ZERO_HOURS:
            break
        deduction = min(segment_values[index][field], remaining)
        segment_values[index][field] = _hours(
            segment_values[index][field] - deduction
        )
        remaining = _hours(remaining - deduction)

    for segment in segment_values:
        segment["worked_hours"] = _hours(
            segment["day_hours"]
            + segment["evening_hours"]
            + segment["night_hours"]
        )


def calculate_attendance_hours(attendance_record):
    """Calculate immutable attendance snapshots and per-calendar-day legs."""
    if attendance_record.check_out is None:
        return _zeroed_calculation()

    local_check_in = _to_tashkent(attendance_record.check_in, "check_in")
    local_check_out = _to_tashkent(attendance_record.check_out, "check_out")
    interval_segments = split_interval_by_midnight(local_check_in, local_check_out)
    segment_values = [
        _raw_segment_hours(segment_date, segment_start, segment_end)
        for segment_date, segment_start, segment_end in interval_segments
    ]
    gross_hours = _hours(
        sum((segment["worked_hours"] for segment in segment_values), ZERO_HOURS)
    )
    if attendance_record.employee.position.meal_break_exempt:
        effective_break = ZERO_HOURS
    else:
        effective_break = min(_hours(attendance_record.break_hours), gross_hours)
    _deduct_break(
        segment_values,
        effective_break,
        attendance_record.shift_type.kind,
    )

    segments = []
    for segment in segment_values:
        is_holiday = get_day_type(segment["segment_date"]) == "HOLIDAY"
        holiday_hours = segment["worked_hours"] if is_holiday else ZERO_HOURS
        segments.append(
            {
                "segment_date": segment["segment_date"],
                "worked_hours": segment["worked_hours"],
                "day_hours": segment["day_hours"],
                "evening_hours": segment["evening_hours"],
                "night_hours": segment["night_hours"],
                "holiday_hours": holiday_hours,
            }
        )

    return {
        "break_hours": effective_break,
        "worked_hours": _hours(
            sum((segment["worked_hours"] for segment in segments), ZERO_HOURS)
        ),
        "day_hours": _hours(
            sum((segment["day_hours"] for segment in segments), ZERO_HOURS)
        ),
        "evening_hours": _hours(
            sum((segment["evening_hours"] for segment in segments), ZERO_HOURS)
        ),
        "night_hours": _hours(
            sum((segment["night_hours"] for segment in segments), ZERO_HOURS)
        ),
        "holiday_hours": _hours(
            sum((segment["holiday_hours"] for segment in segments), ZERO_HOURS)
        ),
        "segments": segments,
    }


def _validate_work_date(*, employee, work_date):
    if work_date < employee.hire_date:
        raise AttendanceValidationError(
            "Work date cannot be earlier than employee hire date.",
            field="work_date",
        )
    if employee.termination_date and work_date > employee.termination_date:
        raise AttendanceValidationError(
            "Work date cannot be later than employee termination date.",
            field="work_date",
        )


def _validate_check_times(*, work_date, check_in, check_out):
    local_check_in = _to_tashkent(check_in, "check_in")
    if local_check_in.date() != work_date:
        raise AttendanceValidationError(
            "Work date must match the Asia/Tashkent check-in date.",
            field="work_date",
        )
    if check_out is not None:
        local_check_out = _to_tashkent(check_out, "check_out")
        if local_check_out <= local_check_in:
            raise AttendanceValidationError(
                "Check-out must be later than check-in.", field="check_out"
            )


def _validate_shift_assignment(*, shift_assignment, employee, shift_type, work_date):
    if shift_assignment is None:
        return
    if shift_assignment.employee_id != employee.pk:
        raise AttendanceValidationError(
            "Shift assignment belongs to a different employee.",
            field="shift_assignment",
        )
    if shift_assignment.shift_type_id != shift_type.pk:
        raise AttendanceValidationError(
            "Shift assignment has a different shift type.",
            field="shift_assignment",
        )
    if shift_assignment.work_date != work_date:
        raise AttendanceValidationError(
            "Shift assignment has a different work date.",
            field="shift_assignment",
        )


def _resolve_break_hours(*, employee, shift_type, check_in, check_out, break_hours):
    if check_out is None or employee.position.meal_break_exempt:
        return ZERO_HOURS
    requested_break = (
        shift_type.default_break_hours if break_hours is None else Decimal(break_hours)
    )
    requested_break = _hours(requested_break)
    if requested_break < ZERO_HOURS:
        raise AttendanceValidationError(
            "Break hours cannot be negative.", field="break_hours"
        )
    gross_hours = _duration_hours(
        _to_tashkent(check_in, "check_in"),
        _to_tashkent(check_out, "check_out"),
    )
    return min(requested_break, gross_hours)


def _attendance_dates(check_in, check_out):
    local_check_in = _to_tashkent(check_in, "check_in")
    if check_out is None:
        return local_check_in.date(), local_check_in.date()
    segments = split_interval_by_midnight(check_in, check_out)
    return segments[0][0], segments[-1][0]


def _validate_no_active_absence(*, employee, check_in, check_out):
    date_from, date_to = _attendance_dates(check_in, check_out)
    conflict_exists = (
        AbsenceRecord.objects.filter(
            employee=employee,
            start_date__lte=date_to,
            end_date__gte=date_from,
        )
        .exclude(
            status__in=[
                AbsenceRecord.Status.REJECTED,
                AbsenceRecord.Status.CANCELLED,
            ]
        )
        .exists()
    )
    if conflict_exists:
        raise AttendanceValidationError(
            "Attendance conflicts with an active absence.", field="work_date"
        )


def _validate_unique_check_in(*, employee, work_date, check_in, exclude_ids=()):
    records = AttendanceRecord.objects.filter(
        employee=employee, work_date=work_date, check_in=check_in
    )
    if exclude_ids:
        records = records.exclude(pk__in=exclude_ids)
    if records.exists():
        raise AttendanceValidationError(
            "An attendance record already exists for this check-in.", field="check_in"
        )


def _attendance_lineage_ids(record):
    ids = []
    while record is not None and record.pk not in ids:
        ids.append(record.pk)
        record = record.supersedes
    return ids


def _apply_calculation(attendance_record, calculation):
    attendance_record.break_hours = calculation["break_hours"]
    attendance_record.worked_hours = calculation["worked_hours"]
    attendance_record.day_hours = calculation["day_hours"]
    attendance_record.evening_hours = calculation["evening_hours"]
    attendance_record.night_hours = calculation["night_hours"]
    attendance_record.holiday_hours = calculation["holiday_hours"]


def _replace_day_segments(attendance_record, segments):
    attendance_record.day_segments.all().delete()
    AttendanceDaySegment.objects.bulk_create(
        [
            AttendanceDaySegment(
                attendance_record=attendance_record,
                segment_date=segment["segment_date"],
                worked_hours=segment["worked_hours"],
                day_hours=segment["day_hours"],
                evening_hours=segment["evening_hours"],
                night_hours=segment["night_hours"],
                holiday_hours=segment["holiday_hours"],
            )
            for segment in segments
        ]
    )


@transaction.atomic
def record_attendance(
    *,
    employee,
    shift_type,
    work_date,
    check_in,
    check_out=None,
    shift_assignment=None,
    break_hours=None,
    status=AttendanceRecord.Status.DRAFT,
    notes="",
    supersedes=None,
):
    _validate_work_date(employee=employee, work_date=work_date)
    _validate_check_times(
        work_date=work_date,
        check_in=check_in,
        check_out=check_out,
    )
    _validate_shift_assignment(
        shift_assignment=shift_assignment,
        employee=employee,
        shift_type=shift_type,
        work_date=work_date,
    )
    _validate_no_active_absence(
        employee=employee,
        check_in=check_in,
        check_out=check_out,
    )
    _validate_unique_check_in(
        employee=employee, work_date=work_date, check_in=check_in,
        exclude_ids=_attendance_lineage_ids(supersedes),
    )
    effective_break = _resolve_break_hours(
        employee=employee,
        shift_type=shift_type,
        check_in=check_in,
        check_out=check_out,
        break_hours=break_hours,
    )
    attendance_record = AttendanceRecord.objects.create(
        employee=employee,
        shift_type=shift_type,
        work_date=work_date,
        check_in=check_in,
        check_out=check_out,
        shift_assignment=shift_assignment,
        break_hours=effective_break,
        status=status,
        notes=notes,
        supersedes=supersedes,
    )
    calculation = calculate_attendance_hours(attendance_record)
    _apply_calculation(attendance_record, calculation)
    attendance_record.save()
    _replace_day_segments(attendance_record, calculation["segments"])
    return attendance_record


@transaction.atomic
def update_attendance(attendance_record, **fields):
    attendance_record = AttendanceRecord.objects.select_for_update().get(
        pk=attendance_record.pk
    )
    if attendance_record.status in {
        AttendanceRecord.Status.APPROVED,
        AttendanceRecord.Status.LOCKED,
    }:
        raise AttendanceValidationError(
            "Approved or locked attendance records cannot be updated."
        )
    calculated_fields = {
        "worked_hours",
        "day_hours",
        "evening_hours",
        "night_hours",
        "holiday_hours",
    }
    if calculated_fields.intersection(fields):
        raise AttendanceValidationError("Calculated attendance fields cannot be set.")

    employee = fields.get("employee", attendance_record.employee)
    if attendance_record.supersedes_id and employee.pk != attendance_record.employee_id:
        raise AttendanceValidationError(
            "A correction cannot change the employee.", field="employee"
        )
    shift_type = fields.get("shift_type", attendance_record.shift_type)
    work_date = fields.get("work_date", attendance_record.work_date)
    check_in = fields.get("check_in", attendance_record.check_in)
    check_out = fields.get("check_out", attendance_record.check_out)
    shift_assignment = fields.get(
        "shift_assignment", attendance_record.shift_assignment
    )
    _validate_work_date(employee=employee, work_date=work_date)
    _validate_check_times(
        work_date=work_date,
        check_in=check_in,
        check_out=check_out,
    )
    _validate_shift_assignment(
        shift_assignment=shift_assignment,
        employee=employee,
        shift_type=shift_type,
        work_date=work_date,
    )
    _validate_no_active_absence(
        employee=employee,
        check_in=check_in,
        check_out=check_out,
    )
    _validate_unique_check_in(
        employee=employee, work_date=work_date, check_in=check_in,
        exclude_ids=_attendance_lineage_ids(attendance_record),
    )
    if "break_hours" in fields:
        requested_break = fields["break_hours"]
    elif (
        "employee" in fields
        or "shift_type" in fields
        or (attendance_record.check_out is None and check_out is not None)
    ):
        requested_break = None
    else:
        requested_break = attendance_record.break_hours
    effective_break = _resolve_break_hours(
        employee=employee,
        shift_type=shift_type,
        check_in=check_in,
        check_out=check_out,
        break_hours=requested_break,
    )
    for field, value in fields.items():
        if field != "break_hours":
            setattr(attendance_record, field, value)
    attendance_record.break_hours = effective_break
    calculation = calculate_attendance_hours(attendance_record)
    _apply_calculation(attendance_record, calculation)
    attendance_record.save()
    _replace_day_segments(attendance_record, calculation["segments"])
    return attendance_record


@transaction.atomic
def correct_attendance(attendance_record, **fields):
    original = AttendanceRecord.objects.select_for_update().get(pk=attendance_record.pk)
    if original.status not in {AttendanceRecord.Status.APPROVED, AttendanceRecord.Status.LOCKED}:
        raise AttendanceValidationError("Only approved or locked attendance can be corrected.")
    if AttendanceRecord.objects.filter(supersedes=original).exists():
        raise AttendanceValidationError("This attendance already has a correction.")
    if fields.get("employee", original.employee) != original.employee:
        raise AttendanceValidationError("A correction cannot change the employee.", field="employee")
    values = {
        "employee": original.employee,
        "shift_type": original.shift_type,
        "shift_assignment": original.shift_assignment,
        "work_date": original.work_date,
        "check_in": original.check_in,
        "check_out": original.check_out,
        "break_hours": original.break_hours,
        "notes": original.notes,
    }
    values.update(fields)
    values["status"] = AttendanceRecord.Status.DRAFT
    return record_attendance(**values, supersedes=original)


def _validate_absence_window(*, employee, start_date, end_date):
    if end_date < start_date:
        raise AttendanceValidationError(
            "End date cannot be earlier than start date.", field="end_date"
        )
    if start_date < employee.hire_date:
        raise AttendanceValidationError(
            "Absence cannot start before employee hire date.", field="start_date"
        )
    if employee.termination_date and end_date > employee.termination_date:
        raise AttendanceValidationError(
            "Absence cannot end after employee termination date.", field="end_date"
        )


def _is_active_absence_status(status):
    return status not in {
        AbsenceRecord.Status.REJECTED,
        AbsenceRecord.Status.CANCELLED,
    }


def _validate_absence_overlap(*, employee, start_date, end_date, exclude_pk=None):
    queryset = AbsenceRecord.objects.filter(
        employee=employee,
        start_date__lte=end_date,
        end_date__gte=start_date,
    ).exclude(
        status__in=[
            AbsenceRecord.Status.REJECTED,
            AbsenceRecord.Status.CANCELLED,
        ]
    )
    if exclude_pk is not None:
        queryset = queryset.exclude(pk=exclude_pk)
    if queryset.exists():
        raise AttendanceValidationError(
            "Absence overlaps an active absence record.", field="start_date"
        )


def _validate_no_attendance(*, employee, start_date, end_date):
    if AttendanceRecord.objects.filter(employee=employee).filter(
        Q(work_date__range=(start_date, end_date))
        | Q(day_segments__segment_date__range=(start_date, end_date))
    ).exclude(
        superseded_by__status__in=[
            AttendanceRecord.Status.APPROVED, AttendanceRecord.Status.LOCKED,
        ],
    ).exists():
        raise AttendanceValidationError(
            "Absence conflicts with an attendance record.", field="start_date"
        )


@transaction.atomic
def create_absence(
    *,
    employee,
    absence_type,
    start_date,
    end_date,
    status=AbsenceRecord.Status.PENDING,
    reason="",
    approved_by=None,
):
    _validate_absence_window(
        employee=employee,
        start_date=start_date,
        end_date=end_date,
    )
    if _is_active_absence_status(status):
        _validate_no_attendance(employee=employee, start_date=start_date, end_date=end_date)
        _validate_absence_overlap(
            employee=employee,
            start_date=start_date,
            end_date=end_date,
        )
    return AbsenceRecord.objects.create(
        employee=employee,
        absence_type=absence_type,
        start_date=start_date,
        end_date=end_date,
        status=status,
        reason=reason,
        approved_by=approved_by,
    )


@transaction.atomic
def update_absence(absence_record, **fields):
    absence_record = AbsenceRecord.objects.select_for_update().get(pk=absence_record.pk)
    if "status" in fields:
        raise AttendanceValidationError(
            "Use an absence status transition helper.", field="status"
        )
    if absence_record.status in {
        AbsenceRecord.Status.REJECTED,
        AbsenceRecord.Status.CANCELLED,
    }:
        raise AttendanceValidationError("Rejected or cancelled absences cannot be updated.")
    employee = fields.get("employee", absence_record.employee)
    start_date = fields.get("start_date", absence_record.start_date)
    end_date = fields.get("end_date", absence_record.end_date)
    _validate_absence_window(
        employee=employee,
        start_date=start_date,
        end_date=end_date,
    )
    _validate_no_attendance(employee=employee, start_date=start_date, end_date=end_date)
    _validate_absence_overlap(
        employee=employee,
        start_date=start_date,
        end_date=end_date,
        exclude_pk=absence_record.pk,
    )
    for field, value in fields.items():
        setattr(absence_record, field, value)
    absence_record.save()
    return absence_record


@transaction.atomic
def approve_absence(absence_record, *, approved_by):
    absence_record = AbsenceRecord.objects.select_for_update().get(pk=absence_record.pk)
    if absence_record.status != AbsenceRecord.Status.PENDING:
        raise AttendanceValidationError("Only pending absences can be approved.")
    absence_record.status = AbsenceRecord.Status.APPROVED
    absence_record.approved_by = approved_by
    absence_record.save(update_fields=["status", "approved_by", "updated_at"])
    return absence_record


@transaction.atomic
def reject_absence(absence_record):
    absence_record = AbsenceRecord.objects.select_for_update().get(pk=absence_record.pk)
    if absence_record.status != AbsenceRecord.Status.PENDING:
        raise AttendanceValidationError("Only pending absences can be rejected.")
    absence_record.status = AbsenceRecord.Status.REJECTED
    absence_record.save(update_fields=["status", "updated_at"])
    return absence_record


@transaction.atomic
def cancel_absence(absence_record):
    absence_record = AbsenceRecord.objects.select_for_update().get(pk=absence_record.pk)
    if absence_record.status not in {
        AbsenceRecord.Status.PENDING,
        AbsenceRecord.Status.APPROVED,
    }:
        raise AttendanceValidationError("Only pending or approved absences can be cancelled.")
    absence_record.status = AbsenceRecord.Status.CANCELLED
    absence_record.save(update_fields=["status", "updated_at"])
    return absence_record


@transaction.atomic
def delete_attendance(attendance_record):
    record = AttendanceRecord.objects.select_for_update().get(pk=attendance_record.pk)
    if record.status in {AttendanceRecord.Status.APPROVED, AttendanceRecord.Status.LOCKED}:
        raise AttendanceValidationError("Approved or locked attendance records cannot be deleted.")
    record.delete()


@transaction.atomic
def delete_absence(absence_record):
    record = AbsenceRecord.objects.select_for_update().get(pk=absence_record.pk)
    if record.status != AbsenceRecord.Status.PENDING:
        raise AttendanceValidationError("Only pending absences can be deleted.")
    record.delete()
