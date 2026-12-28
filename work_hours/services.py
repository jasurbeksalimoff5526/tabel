from collections import defaultdict
from datetime import timedelta
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_UP
from zoneinfo import ZoneInfo

from django.db import transaction
from django.db.models.deletion import ProtectedError
from django.utils import timezone

from attendance.models import AbsenceRecord
from attendance.selectors import (
    get_employee_absences_for_period,
    get_employee_segments_for_period,
)
from schedules.models import CalendarDay
from schedules.selectors import get_day_type, is_pre_holiday_date

from .models import EmployeeWorkHours, NormAdjustment, NormAdjustmentLine, NormPeriod


TASHKENT_TZ = ZoneInfo("Asia/Tashkent")
HOUR_QUANTUM = Decimal("0.01")
ZERO_HOURS = Decimal("0.00")
ONE_HUNDREDTH = Decimal("0.01")


class WorkHoursValidationError(ValueError):
    def __init__(self, message, field=None):
        super().__init__(message)
        self.field = field


def _hours(value):
    return Decimal(value).quantize(HOUR_QUANTUM, rounding=ROUND_HALF_UP)


def _date_range(start_date, end_date):
    if end_date < start_date:
        raise WorkHoursValidationError(
            "Period end cannot be earlier than period start.", field="period_end"
        )
    current = start_date
    while current <= end_date:
        yield current
        current += timedelta(days=1)


def _validate_norm_period_scope(*, scope, department, team, employee):
    target_count = sum(value is not None for value in (department, team, employee))
    expected_target = {
        NormPeriod.Scope.GLOBAL: None,
        NormPeriod.Scope.DEPARTMENT: "department",
        NormPeriod.Scope.TEAM: "team",
        NormPeriod.Scope.EMPLOYEE: "employee",
    }.get(scope)
    if expected_target is None and scope != NormPeriod.Scope.GLOBAL:
        raise WorkHoursValidationError("Invalid norm period scope.", field="scope")
    if expected_target is None and target_count:
        raise WorkHoursValidationError(
            "Global norm periods cannot have a scope target.", field="scope"
        )
    if expected_target is not None and (
        target_count != 1 or locals()[expected_target] is None
    ):
        raise WorkHoursValidationError(
            "Norm period scope must have exactly its matching target.", field="scope"
        )


def _scope_queryset(*, scope, department, team, employee):
    queryset = NormPeriod.objects.select_for_update().filter(scope=scope)
    if scope == NormPeriod.Scope.DEPARTMENT:
        return queryset.filter(department=department)
    if scope == NormPeriod.Scope.TEAM:
        return queryset.filter(team=team)
    if scope == NormPeriod.Scope.EMPLOYEE:
        return queryset.filter(employee=employee)
    return queryset


def _validate_norm_period_overlap(
    *,
    period_start,
    period_end,
    scope,
    department=None,
    team=None,
    employee=None,
    exclude_pk=None,
):
    queryset = _scope_queryset(
        scope=scope,
        department=department,
        team=team,
        employee=employee,
    ).filter(period_start__lte=period_end, period_end__gte=period_start)
    if exclude_pk is not None:
        queryset = queryset.exclude(pk=exclude_pk)
    if queryset.exists():
        raise WorkHoursValidationError(
            "Norm period overlaps an existing period for this scope target.",
            field="period_start",
        )


@transaction.atomic
def create_norm_period(
    *,
    period_start,
    period_end,
    scope,
    norm_hours,
    department=None,
    team=None,
    employee=None,
):
    if period_end < period_start:
        raise WorkHoursValidationError(
            "Period end cannot be earlier than period start.", field="period_end"
        )
    norm_hours = _hours(norm_hours)
    if norm_hours < ZERO_HOURS:
        raise WorkHoursValidationError("Norm hours cannot be negative.", field="norm_hours")
    _validate_norm_period_scope(
        scope=scope,
        department=department,
        team=team,
        employee=employee,
    )
    _validate_norm_period_overlap(
        period_start=period_start,
        period_end=period_end,
        scope=scope,
        department=department,
        team=team,
        employee=employee,
    )
    return NormPeriod.objects.create(
        period_start=period_start,
        period_end=period_end,
        scope=scope,
        norm_hours=norm_hours,
        department=department,
        team=team,
        employee=employee,
    )


@transaction.atomic
def update_norm_period(norm_period, **fields):
    norm_period = NormPeriod.objects.select_for_update().get(pk=norm_period.pk)
    if norm_period.applied_work_hour_summaries.filter(
        status__in=[
            EmployeeWorkHours.Status.APPROVED,
            EmployeeWorkHours.Status.LOCKED,
        ]
    ).exists():
        raise WorkHoursValidationError(
            "A norm period used by approved or locked summaries cannot be updated."
        )
    period_start = fields.get("period_start", norm_period.period_start)
    period_end = fields.get("period_end", norm_period.period_end)
    scope = fields.get("scope", norm_period.scope)
    department = fields.get("department", norm_period.department)
    team = fields.get("team", norm_period.team)
    employee = fields.get("employee", norm_period.employee)
    norm_hours = _hours(fields.get("norm_hours", norm_period.norm_hours))
    if period_end < period_start:
        raise WorkHoursValidationError(
            "Period end cannot be earlier than period start.", field="period_end"
        )
    if norm_hours < ZERO_HOURS:
        raise WorkHoursValidationError("Norm hours cannot be negative.", field="norm_hours")
    _validate_norm_period_scope(
        scope=scope,
        department=department,
        team=team,
        employee=employee,
    )
    _validate_norm_period_overlap(
        period_start=period_start,
        period_end=period_end,
        scope=scope,
        department=department,
        team=team,
        employee=employee,
        exclude_pk=norm_period.pk,
    )
    for field, value in fields.items():
        setattr(norm_period, field, value)
    norm_period.norm_hours = norm_hours
    norm_period.save()
    return norm_period


@transaction.atomic
def delete_norm_period(norm_period):
    norm_period = NormPeriod.objects.select_for_update().get(pk=norm_period.pk)
    if norm_period.applied_work_hour_summaries.exists():
        raise WorkHoursValidationError("A norm period referenced by a summary cannot be deleted.")
    try:
        norm_period.delete()
    except ProtectedError as exc:
        raise WorkHoursValidationError("This norm period is in use.") from exc


def _employment_period(employee, period_start, period_end):
    start_date = max(period_start, employee.hire_date)
    end_date = min(period_end, employee.termination_date or period_end)
    if end_date < start_date:
        return None, None
    return start_date, end_date


def _approved_absences_by_date(employee, period_start, period_end):
    absence_by_date = {}
    absence_counts = defaultdict(int)
    for absence in get_employee_absences_for_period(
        employee, period_start, period_end
    ).filter(status=AbsenceRecord.Status.APPROVED):
        start_date = max(absence.start_date, period_start)
        end_date = min(absence.end_date, period_end)
        for absence_date in _date_range(start_date, end_date):
            absence_by_date[absence_date] = absence
            absence_counts[absence.absence_type] += 1
    return absence_by_date, absence_counts


def calculate_individual_norm(employee, period_start, period_end):
    """Return individual norm hours and required employment/absence day counts."""
    list(_date_range(period_start, period_end))
    employment_start, employment_end = _employment_period(
        employee, period_start, period_end
    )
    metrics = {
        "individual_norm_hours": ZERO_HOURS,
        "work_period_days": 0,
        "rest_days": 0,
        "vacation_days": 0,
        "maternity_days": 0,
        "sick_leave_days": 0,
        "other_excused_days": 0,
        "unexcused_days": 0,
        "admin_leave_days": 0,
    }
    if employment_start is None:
        return metrics

    absences_by_date, absence_counts = _approved_absences_by_date(
        employee, employment_start, employment_end
    )
    absence_metric_names = {
        AbsenceRecord.AbsenceType.VACATION: "vacation_days",
        AbsenceRecord.AbsenceType.MATERNITY: "maternity_days",
        AbsenceRecord.AbsenceType.SICK_LEAVE: "sick_leave_days",
        AbsenceRecord.AbsenceType.OTHER_EXCUSED: "other_excused_days",
        AbsenceRecord.AbsenceType.UNEXCUSED: "unexcused_days",
        AbsenceRecord.AbsenceType.ADMIN_LEAVE: "admin_leave_days",
    }
    for absence_type, metric_name in absence_metric_names.items():
        metrics[metric_name] = absence_counts[absence_type]

    for calendar_date in _date_range(employment_start, employment_end):
        metrics["work_period_days"] += 1
        day_type = get_day_type(calendar_date)
        is_rest_day = day_type in {
            CalendarDay.DayType.SUNDAY,
            CalendarDay.DayType.HOLIDAY,
        }
        if employee.work_regime == employee.WorkRegime.FIVE_DAY:
            is_rest_day = is_rest_day or day_type == CalendarDay.DayType.SATURDAY
            base_norm = (
                Decimal("8.00")
                if day_type == CalendarDay.DayType.WORKDAY
                else ZERO_HOURS
            )
        else:
            base_norm = {
                CalendarDay.DayType.WORKDAY: Decimal("7.00"),
                CalendarDay.DayType.SATURDAY: Decimal("5.00"),
            }.get(day_type, ZERO_HOURS)
        absence = absences_by_date.get(calendar_date)
        if is_rest_day and (
            absence is None
            or absence.absence_type != AbsenceRecord.AbsenceType.VACATION
        ):
            metrics["rest_days"] += 1
        if calendar_date in absences_by_date:
            continue
        if base_norm > ZERO_HOURS and is_pre_holiday_date(calendar_date):
            base_norm = max(ZERO_HOURS, base_norm - Decimal("1.00"))
        metrics["individual_norm_hours"] = _hours(
            metrics["individual_norm_hours"] + base_norm
        )
    return metrics


def resolve_effective_norm_period(employee, period_start, period_end):
    periods = NormPeriod.objects.filter(
        period_start=period_start,
        period_end=period_end,
    )
    candidates = (
        periods.filter(scope=NormPeriod.Scope.EMPLOYEE, employee=employee).first(),
        periods.filter(scope=NormPeriod.Scope.TEAM, team=employee.team).first()
        if employee.team_id
        else None,
        periods.filter(
            scope=NormPeriod.Scope.DEPARTMENT,
            department=employee.department,
        ).first(),
        periods.filter(scope=NormPeriod.Scope.GLOBAL).first(),
    )
    return next((period for period in candidates if period is not None), None)


def aggregate_actual_hours(employee, period_start, period_end):
    totals = {
        "actual_total_hours": ZERO_HOURS,
        "actual_day_hours": ZERO_HOURS,
        "actual_evening_hours": ZERO_HOURS,
        "actual_night_hours": ZERO_HOURS,
        "actual_holiday_hours": ZERO_HOURS,
    }
    segments = list(
        get_employee_segments_for_period(employee, period_start, period_end)
    )
    fields = {
        "actual_total_hours": "worked_hours",
        "actual_day_hours": "day_hours",
        "actual_evening_hours": "evening_hours",
        "actual_night_hours": "night_hours",
        "actual_holiday_hours": "holiday_hours",
    }
    for segment in segments:
        for total_name, segment_name in fields.items():
            totals[total_name] = _hours(
                totals[total_name] + getattr(segment, segment_name)
            )
    return totals, segments


def _week_start(calendar_date):
    return calendar_date - timedelta(days=calendar_date.weekday())


def _period_week_starts(period_start, period_end):
    current = _week_start(period_start)
    final = _week_start(period_end)
    weeks = []
    while current <= final:
        weeks.append(current)
        current += timedelta(days=7)
    return weeks


def _even_week_targets(amount, week_starts):
    if not week_starts:
        return {}
    base = (amount / Decimal(len(week_starts))).quantize(
        HOUR_QUANTUM,
        rounding=ROUND_DOWN,
    )
    targets = {week_start: base for week_start in week_starts}
    remainder = _hours(amount - base * Decimal(len(week_starts)))
    for week_start in week_starts:
        if remainder <= ZERO_HOURS:
            break
        targets[week_start] = _hours(targets[week_start] + ONE_HUNDREDTH)
        remainder = _hours(remainder - ONE_HUNDREDTH)
    return targets


def _segment_sort_key(segment):
    record = segment.attendance_record
    return (segment.segment_date, record.check_in, segment.pk)


def _take_from_candidates(
    candidates,
    requested_hours,
    deductions,
    segment_remaining,
    record_remaining,
):
    remaining = requested_hours
    for segment in candidates:
        if remaining <= ZERO_HOURS:
            break
        available = min(
            segment_remaining[segment.pk],
            record_remaining[segment.attendance_record_id],
        )
        if available <= ZERO_HOURS:
            continue
        deducted = min(available, remaining)
        deductions[segment.pk] = _hours(deductions[segment.pk] + deducted)
        segment_remaining[segment.pk] = _hours(
            segment_remaining[segment.pk] - deducted
        )
        record_remaining[segment.attendance_record_id] = _hours(
            record_remaining[segment.attendance_record_id] - deducted
        )
        remaining = _hours(remaining - deducted)
    return remaining


def _allocate_phase_by_week(
    candidates,
    requested_hours,
    period_start,
    period_end,
    deductions,
    segment_remaining,
    record_remaining,
):
    if requested_hours <= ZERO_HOURS or not candidates:
        return requested_hours
    ordered = sorted(candidates, key=_segment_sort_key)
    week_starts = _period_week_starts(period_start, period_end)
    targets = _even_week_targets(requested_hours, week_starts)
    remaining = requested_hours
    for week_start in week_starts:
        week_candidates = [
            segment
            for segment in ordered
            if _week_start(segment.segment_date) == week_start
        ]
        remaining = _take_from_candidates(
            week_candidates,
            min(targets[week_start], remaining),
            deductions,
            segment_remaining,
            record_remaining,
        ) + max(ZERO_HOURS, remaining - min(targets[week_start], remaining))
    return _take_from_candidates(
        ordered,
        remaining,
        deductions,
        segment_remaining,
        record_remaining,
    )


def _automatic_deductions(
    segments,
    excess_hours,
    period_start,
    period_end,
    min_retained_hours,
):
    records = defaultdict(lambda: {"regular": ZERO_HOURS, "holiday": ZERO_HOURS})
    for segment in segments:
        record = records[segment.attendance_record_id]
        if segment.holiday_hours > ZERO_HOURS:
            record["holiday"] = _hours(record["holiday"] + segment.worked_hours)
        else:
            record["regular"] = _hours(record["regular"] + segment.worked_hours)
    record_remaining = {
        record_id: max(
            ZERO_HOURS,
            values["regular"]
            - max(ZERO_HOURS, min_retained_hours - values["holiday"]),
        )
        for record_id, values in records.items()
    }
    segment_remaining = {
        segment.pk: segment.worked_hours
        for segment in segments
        if segment.holiday_hours == ZERO_HOURS
    }
    day_segments = [
        segment
        for segment in segments
        if segment.holiday_hours == ZERO_HOURS
        and segment.attendance_record.shift_type.kind == "DAY"
    ]
    night_segments = [
        segment
        for segment in segments
        if segment.holiday_hours == ZERO_HOURS
        and segment.attendance_record.shift_type.kind == "NIGHT"
    ]
    deductions = defaultdict(lambda: ZERO_HOURS)
    remaining = _allocate_phase_by_week(
        day_segments,
        excess_hours,
        period_start,
        period_end,
        deductions,
        segment_remaining,
        record_remaining,
    )
    remaining = _allocate_phase_by_week(
        night_segments,
        remaining,
        period_start,
        period_end,
        deductions,
        segment_remaining,
        record_remaining,
    )
    return deductions, _hours(remaining)


def _component_deductions(segment, deducted_hours):
    remaining = deducted_hours
    values = {
        "day": ZERO_HOURS,
        "evening": ZERO_HOURS,
        "night": ZERO_HOURS,
    }
    component_fields = {
        "day": "day_hours",
        "evening": "evening_hours",
        "night": "night_hours",
    }
    priority = (
        ("night", "evening", "day")
        if segment.attendance_record.shift_type.kind == "NIGHT"
        else ("day", "evening", "night")
    )
    for component in priority:
        if remaining <= ZERO_HOURS:
            break
        available = getattr(segment, component_fields[component])
        deduction = min(available, remaining)
        values[component] = _hours(deduction)
        remaining = _hours(remaining - deduction)
    if remaining > ZERO_HOURS:
        raise WorkHoursValidationError(
            "Deduction cannot exceed the segment worked hours.", field="deducted_hours"
        )
    return values


def _replace_adjustment_lines(adjustment, deductions, segments):
    adjustment.lines.all().delete()
    segment_by_id = {segment.pk: segment for segment in segments}
    lines = []
    for segment_id, deducted_hours in deductions.items():
        if deducted_hours <= ZERO_HOURS:
            continue
        segment = segment_by_id[segment_id]
        components = _component_deductions(segment, deducted_hours)
        lines.append(
            NormAdjustmentLine(
                adjustment=adjustment,
                attendance_segment=segment,
                segment_date=segment.segment_date,
                week_start=_week_start(segment.segment_date),
                deducted_hours=deducted_hours,
                deducted_day_hours=components["day"],
                deducted_evening_hours=components["evening"],
                deducted_night_hours=components["night"],
                deducted_holiday_hours=(
                    deducted_hours if segment.holiday_hours > ZERO_HOURS else ZERO_HOURS
                ),
                night_deducted=segment.attendance_record.shift_type.kind == "NIGHT",
            )
        )
    NormAdjustmentLine.objects.bulk_create(lines)


def _apply_adjustment_totals(work_hours, adjustment=None):
    deducted_total = ZERO_HOURS
    deducted_day = ZERO_HOURS
    deducted_evening = ZERO_HOURS
    deducted_night = ZERO_HOURS
    deducted_holiday = ZERO_HOURS
    night_deducted = False
    unabsorbed = work_hours.excess_hours
    if adjustment is not None:
        for line in adjustment.lines.all():
            deducted_total = _hours(deducted_total + line.deducted_hours)
            deducted_day = _hours(deducted_day + line.deducted_day_hours)
            deducted_evening = _hours(deducted_evening + line.deducted_evening_hours)
            deducted_night = _hours(deducted_night + line.deducted_night_hours)
            deducted_holiday = _hours(
                deducted_holiday + line.deducted_holiday_hours
            )
            night_deducted = night_deducted or line.night_deducted
        unabsorbed = adjustment.unabsorbed_excess_hours
    work_hours.adjusted_total_hours = _hours(
        work_hours.actual_total_hours - deducted_total
    )
    work_hours.adjusted_day_hours = _hours(work_hours.actual_day_hours - deducted_day)
    work_hours.adjusted_evening_hours = _hours(
        work_hours.actual_evening_hours - deducted_evening
    )
    work_hours.adjusted_night_hours = _hours(
        work_hours.actual_night_hours - deducted_night
    )
    work_hours.adjusted_holiday_hours = _hours(
        work_hours.actual_holiday_hours - deducted_holiday
    )
    work_hours.unabsorbed_excess_hours = _hours(unabsorbed)
    work_hours.night_deducted = night_deducted


def _get_editable_adjustment(work_hours):
    try:
        adjustment = work_hours.norm_adjustment
    except NormAdjustment.DoesNotExist:
        return None
    if adjustment.status == NormAdjustment.Status.APPLIED:
        raise WorkHoursValidationError("Applied norm adjustments are immutable.")
    return adjustment


def _ensure_recalculable(work_hours):
    if work_hours.status in {
        EmployeeWorkHours.Status.APPROVED,
        EmployeeWorkHours.Status.LOCKED,
    }:
        raise WorkHoursValidationError(
            "Approved or locked work-hour summaries cannot be recalculated."
        )
    _get_editable_adjustment(work_hours)


@transaction.atomic
def create_employee_work_hours(*, employee, period_start, period_end):
    if period_end < period_start:
        raise WorkHoursValidationError(
            "Period end cannot be earlier than period start.", field="period_end"
        )
    if EmployeeWorkHours.objects.filter(
        employee=employee, period_start=period_start, period_end=period_end
    ).exists():
        raise WorkHoursValidationError("A summary already exists for this employee and period.")
    return EmployeeWorkHours.objects.create(
        employee=employee,
        period_start=period_start,
        period_end=period_end,
    )


@transaction.atomic
def update_employee_work_hours(work_hours, **fields):
    work_hours = EmployeeWorkHours.objects.select_for_update().get(pk=work_hours.pk)
    if work_hours.status != EmployeeWorkHours.Status.DRAFT:
        raise WorkHoursValidationError("Only draft summaries can be edited.")
    employee = fields.get("employee", work_hours.employee)
    start = fields.get("period_start", work_hours.period_start)
    end = fields.get("period_end", work_hours.period_end)
    if end < start:
        raise WorkHoursValidationError(
            "Period end cannot be earlier than period start.", field="period_end"
        )
    if EmployeeWorkHours.objects.filter(
        employee=employee, period_start=start, period_end=end
    ).exclude(pk=work_hours.pk).exists():
        raise WorkHoursValidationError("A summary already exists for this employee and period.")
    for field in ("employee", "period_start", "period_end"):
        if field in fields:
            setattr(work_hours, field, fields[field])
    work_hours.save()
    work_hours.refresh_from_db()
    return work_hours


@transaction.atomic
def delete_employee_work_hours(work_hours):
    work_hours = EmployeeWorkHours.objects.select_for_update().get(pk=work_hours.pk)
    if work_hours.status != EmployeeWorkHours.Status.DRAFT:
        raise WorkHoursValidationError("Only draft summaries can be deleted.")
    work_hours.delete()


@transaction.atomic
def recalculate_employee_work_hours(
    employee_work_hours,
    *,
    min_retained_hours=Decimal("1.00"),
):
    work_hours = EmployeeWorkHours.objects.select_for_update(of=("self",)).select_related(
        "employee",
        "employee__department",
        "employee__team",
    ).get(pk=employee_work_hours.pk)
    _ensure_recalculable(work_hours)
    min_retained_hours = _hours(min_retained_hours)
    if min_retained_hours <= ZERO_HOURS:
        raise WorkHoursValidationError(
            "Minimum retained hours must be positive.", field="min_retained_hours"
        )
    norm_metrics = calculate_individual_norm(
        work_hours.employee,
        work_hours.period_start,
        work_hours.period_end,
    )
    effective_period = resolve_effective_norm_period(
        work_hours.employee,
        work_hours.period_start,
        work_hours.period_end,
    )
    effective_norm = (
        effective_period.norm_hours
        if effective_period is not None
        else norm_metrics["individual_norm_hours"]
    )
    actuals, segments = aggregate_actual_hours(
        work_hours.employee,
        work_hours.period_start,
        work_hours.period_end,
    )
    for field, value in norm_metrics.items():
        setattr(work_hours, field, value)
    for field, value in actuals.items():
        setattr(work_hours, field, value)
    work_hours.effective_norm_period = effective_period
    work_hours.effective_norm_hours = _hours(effective_norm)
    work_hours.deficit_hours = max(
        ZERO_HOURS,
        _hours(work_hours.effective_norm_hours - work_hours.actual_total_hours),
    )
    work_hours.excess_hours = max(
        ZERO_HOURS,
        _hours(work_hours.actual_total_hours - work_hours.effective_norm_hours),
    )
    work_hours.under_norm = work_hours.deficit_hours > ZERO_HOURS
    work_hours.status = EmployeeWorkHours.Status.CALCULATED
    work_hours.calculated_at = timezone.now()
    work_hours.save()

    existing_adjustment = _get_editable_adjustment(work_hours)
    if work_hours.excess_hours <= ZERO_HOURS:
        if existing_adjustment is not None:
            existing_adjustment.delete()
        _apply_adjustment_totals(work_hours)
    else:
        deductions, unabsorbed = _automatic_deductions(
            segments,
            work_hours.excess_hours,
            work_hours.period_start,
            work_hours.period_end,
            min_retained_hours,
        )
        adjustment, _ = NormAdjustment.objects.update_or_create(
            work_hours=work_hours,
            defaults={
                "status": NormAdjustment.Status.DRAFT,
                "mode": NormAdjustment.Mode.AUTO,
                "min_retained_hours": min_retained_hours,
                "excess_hours": work_hours.excess_hours,
                "deducted_hours": _hours(
                    work_hours.excess_hours - unabsorbed
                ),
                "unabsorbed_excess_hours": unabsorbed,
                "allow_holiday_deduction": False,
                "applied_by": None,
                "applied_at": None,
            },
        )
        _replace_adjustment_lines(adjustment, deductions, segments)
        _apply_adjustment_totals(work_hours, adjustment)
    work_hours.save()
    work_hours.refresh_from_db()
    return work_hours


@transaction.atomic
def calculate_employee_work_hours(
    *,
    employee,
    period_start,
    period_end,
    min_retained_hours=Decimal("1.00"),
):
    work_hours, created = EmployeeWorkHours.objects.get_or_create(
        employee=employee,
        period_start=period_start,
        period_end=period_end,
    )
    if not created:
        work_hours = EmployeeWorkHours.objects.select_for_update().get(
            pk=work_hours.pk
        )
    return recalculate_employee_work_hours(
        work_hours,
        min_retained_hours=min_retained_hours,
    )


@transaction.atomic
def recalculate_work_hours_batch(
    *,
    employees,
    period_start,
    period_end,
    min_retained_hours=Decimal("1.00"),
):
    return [
        calculate_employee_work_hours(
            employee=employee,
            period_start=period_start,
            period_end=period_end,
            min_retained_hours=min_retained_hours,
        )
        for employee in employees
    ]


@transaction.atomic
def create_auto_norm_adjustment(work_hours, *, min_retained_hours=Decimal("1.00")):
    work_hours = EmployeeWorkHours.objects.select_for_update().get(pk=work_hours.pk)
    if work_hours.status != EmployeeWorkHours.Status.CALCULATED:
        raise WorkHoursValidationError("Only calculated summaries can receive adjustments.")
    _get_editable_adjustment(work_hours)
    if work_hours.excess_hours <= ZERO_HOURS:
        raise WorkHoursValidationError("There are no excess hours to adjust.")
    work_hours = recalculate_employee_work_hours(
        work_hours, min_retained_hours=min_retained_hours
    )
    if work_hours.excess_hours <= ZERO_HOURS:
        raise WorkHoursValidationError("There are no excess hours to adjust.")
    return NormAdjustment.objects.get(work_hours=work_hours)


@transaction.atomic
def delete_norm_adjustment(adjustment):
    adjustment = NormAdjustment.objects.select_for_update().get(pk=adjustment.pk)
    work_hours = EmployeeWorkHours.objects.select_for_update().get(pk=adjustment.work_hours_id)
    if adjustment.status != NormAdjustment.Status.DRAFT or work_hours.status != EmployeeWorkHours.Status.CALCULATED:
        raise WorkHoursValidationError("Only draft adjustments on calculated summaries can be deleted.")
    adjustment.delete()
    _apply_adjustment_totals(work_hours)
    work_hours.save()


def _normalize_manual_deductions(deductions):
    if isinstance(deductions, dict):
        return list(deductions.items())
    return [
        (item["attendance_segment"], item["deducted_hours"])
        for item in deductions
    ]


@transaction.atomic
def set_manual_norm_adjustment(
    work_hours,
    *,
    deductions,
    allow_holiday_deduction=False,
    min_retained_hours=Decimal("1.00"),
):
    work_hours = EmployeeWorkHours.objects.select_for_update().get(pk=work_hours.pk)
    _ensure_recalculable(work_hours)
    if work_hours.status != EmployeeWorkHours.Status.CALCULATED:
        raise WorkHoursValidationError(
            "Only calculated work-hour summaries can receive adjustments."
        )
    min_retained_hours = _hours(min_retained_hours)
    if min_retained_hours <= ZERO_HOURS:
        raise WorkHoursValidationError(
            "Minimum retained hours must be positive.", field="min_retained_hours"
        )
    segments = list(
        get_employee_segments_for_period(
            work_hours.employee,
            work_hours.period_start,
            work_hours.period_end,
        )
    )
    segment_by_id = {segment.pk: segment for segment in segments}
    normalized = _normalize_manual_deductions(deductions)
    manual_deductions = defaultdict(lambda: ZERO_HOURS)
    record_deductions = defaultdict(lambda: ZERO_HOURS)
    for segment, value in normalized:
        segment_id = getattr(segment, "pk", segment)
        if segment_id not in segment_by_id:
            raise WorkHoursValidationError(
                "Adjustment segment is outside this employee period.",
                field="attendance_segment",
            )
        deducted_hours = _hours(value)
        if deducted_hours < ZERO_HOURS:
            raise WorkHoursValidationError(
                "Deduction cannot be negative.", field="deducted_hours"
            )
        source_segment = segment_by_id[segment_id]
        if (
            source_segment.holiday_hours > ZERO_HOURS
            and deducted_hours > ZERO_HOURS
            and not allow_holiday_deduction
        ):
            raise WorkHoursValidationError(
                "Holiday deductions require explicit confirmation.",
                field="allow_holiday_deduction",
            )
        manual_deductions[segment_id] = _hours(
            manual_deductions[segment_id] + deducted_hours
        )
        if manual_deductions[segment_id] > source_segment.worked_hours:
            raise WorkHoursValidationError(
                "Deduction cannot exceed segment worked hours.",
                field="deducted_hours",
            )
        record_deductions[source_segment.attendance_record_id] = _hours(
            record_deductions[source_segment.attendance_record_id] + deducted_hours
        )
    record_totals = defaultdict(lambda: ZERO_HOURS)
    for segment in segments:
        record_totals[segment.attendance_record_id] = _hours(
            record_totals[segment.attendance_record_id] + segment.worked_hours
        )
    for record_id, deducted_hours in record_deductions.items():
        if deducted_hours > max(ZERO_HOURS, record_totals[record_id] - min_retained_hours):
            raise WorkHoursValidationError(
                "A deduction cannot reduce a shift below retained hours.",
                field="deducted_hours",
            )
    deducted_total = _hours(sum(manual_deductions.values(), ZERO_HOURS))
    if deducted_total > work_hours.excess_hours:
        raise WorkHoursValidationError(
            "Manual deductions cannot exceed excess hours.", field="deducted_hours"
        )
    adjustment, _ = NormAdjustment.objects.update_or_create(
        work_hours=work_hours,
        defaults={
            "status": NormAdjustment.Status.DRAFT,
            "mode": NormAdjustment.Mode.MANUAL,
            "min_retained_hours": min_retained_hours,
            "excess_hours": work_hours.excess_hours,
            "deducted_hours": deducted_total,
            "unabsorbed_excess_hours": _hours(
                work_hours.excess_hours - deducted_total
            ),
            "allow_holiday_deduction": allow_holiday_deduction,
            "applied_by": None,
            "applied_at": None,
        },
    )
    _replace_adjustment_lines(adjustment, manual_deductions, segments)
    _apply_adjustment_totals(work_hours, adjustment)
    work_hours.save()
    return adjustment


@transaction.atomic
def apply_norm_adjustment(adjustment, *, applied_by):
    adjustment = NormAdjustment.objects.select_for_update().select_related(
        "work_hours"
    ).get(pk=adjustment.pk)
    if adjustment.status != NormAdjustment.Status.DRAFT:
        raise WorkHoursValidationError("Only draft adjustments can be applied.")
    if adjustment.work_hours.status != EmployeeWorkHours.Status.CALCULATED:
        raise WorkHoursValidationError(
            "Only calculated work-hour summaries can apply adjustments."
        )
    adjustment.status = NormAdjustment.Status.APPLIED
    adjustment.applied_by = applied_by
    adjustment.applied_at = timezone.now()
    adjustment.save(update_fields=["status", "applied_by", "applied_at", "updated_at"])
    return adjustment


@transaction.atomic
def approve_employee_work_hours(work_hours, *, approved_by):
    work_hours = EmployeeWorkHours.objects.select_for_update().get(pk=work_hours.pk)
    if work_hours.status != EmployeeWorkHours.Status.CALCULATED:
        raise WorkHoursValidationError("Only calculated work-hour summaries can be approved.")
    if work_hours.excess_hours > ZERO_HOURS:
        try:
            adjustment = work_hours.norm_adjustment
        except NormAdjustment.DoesNotExist as exc:
            raise WorkHoursValidationError(
                "Excess hours require an applied norm adjustment."
            ) from exc
        if adjustment.status != NormAdjustment.Status.APPLIED:
            raise WorkHoursValidationError(
                "Excess hours require an applied norm adjustment."
            )
    work_hours.status = EmployeeWorkHours.Status.APPROVED
    work_hours.approved_by = approved_by
    work_hours.approved_at = timezone.now()
    work_hours.save(update_fields=["status", "approved_by", "approved_at", "updated_at"])
    return work_hours


@transaction.atomic
def lock_employee_work_hours(work_hours, *, locked_by):
    work_hours = EmployeeWorkHours.objects.select_for_update().get(pk=work_hours.pk)
    if work_hours.status != EmployeeWorkHours.Status.APPROVED:
        raise WorkHoursValidationError("Only approved work-hour summaries can be locked.")
    work_hours.status = EmployeeWorkHours.Status.LOCKED
    work_hours.locked_by = locked_by
    work_hours.locked_at = timezone.now()
    work_hours.save(update_fields=["status", "locked_by", "locked_at", "updated_at"])
    return work_hours
