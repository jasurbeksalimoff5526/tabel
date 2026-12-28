from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP

from attendance.models import AbsenceRecord
from work_hours.models import EmployeeWorkHours, NormAdjustment

from .selectors import (
    SEGMENT_FIELDS,
    get_approved_absences_by_employee,
    get_calendar_days,
    get_segments_by_employee,
    get_work_hours_by_employee,
)


HOUR_QUANTUM = Decimal("0.01")
ZERO_HOURS = Decimal("0.00")

HOUR_PARTS = tuple(SEGMENT_FIELDS)
VIEWS = ("actual", "adjusted", "display")
ABSENCE_CODES = tuple(AbsenceRecord.AbsenceType.values)

# Metrics owned by EmployeeWorkHours; null until the summary has been calculated.
SUMMARY_HOUR_FIELDS = (
    "individual_norm_hours",
    "effective_norm_hours",
    "deficit_hours",
    "excess_hours",
    "unabsorbed_excess_hours",
)
SUMMARY_DAY_FIELDS = ("work_period_days", "rest_days")
SUMMARY_FIELDS = SUMMARY_HOUR_FIELDS + SUMMARY_DAY_FIELDS

ABSENCE_DAY_FIELDS = {
    AbsenceRecord.AbsenceType.VACATION: "vacation_days",
    AbsenceRecord.AbsenceType.MATERNITY: "maternity_days",
    AbsenceRecord.AbsenceType.SICK_LEAVE: "sick_leave_days",
    AbsenceRecord.AbsenceType.OTHER_EXCUSED: "other_excused_days",
    AbsenceRecord.AbsenceType.UNEXCUSED: "unexcused_days",
    AbsenceRecord.AbsenceType.ADMIN_LEAVE: "admin_leave_days",
}


def _hours(value):
    return Decimal(value).quantize(HOUR_QUANTUM, rounding=ROUND_HALF_UP)


def _zero_breakdown():
    return dict.fromkeys(HOUR_PARTS, ZERO_HOURS)


def _sum_breakdowns(breakdowns):
    breakdowns = list(breakdowns)
    return {
        part: _hours(sum((item[part] for item in breakdowns), ZERO_HOURS))
        for part in HOUR_PARTS
    }


def _sum_known(values):
    """Sum the calculated values; null when nothing has been calculated."""
    known = [value for value in values if value is not None]
    return sum(known[1:], known[0]) if known else None


def _get_adjustment(summary):
    try:
        return summary.norm_adjustment if summary is not None else None
    except NormAdjustment.DoesNotExist:
        return None


def _uses_adjusted_hours(summary, adjustment):
    return (
        adjustment is not None
        and adjustment.status == NormAdjustment.Status.APPLIED
        and summary.status
        in {EmployeeWorkHours.Status.APPROVED, EmployeeWorkHours.Status.LOCKED}
    )


def _actual_by_date(segments):
    actual = {}
    for segment in segments:
        cell = actual.setdefault(segment["segment_date"], _zero_breakdown())
        for part, field in SEGMENT_FIELDS.items():
            cell[part] = _hours(cell[part] + segment[field])
    return actual


def _deductions_by_date(adjustment):
    deductions = {}
    for line in adjustment.lines.all() if adjustment is not None else ():
        cell = deductions.setdefault(line.segment_date, _zero_breakdown())
        for part in HOUR_PARTS:
            field = "deducted_hours" if part == "total" else f"deducted_{part}_hours"
            cell[part] = _hours(cell[part] + getattr(line, field))
    return deductions


def _absence_codes_by_date(absences, period_start, period_end):
    codes = {}
    for absence in absences:
        start = max(absence["start_date"], period_start)
        end = min(absence["end_date"], period_end)
        for offset in range((end - start).days + 1):
            codes[start + timedelta(days=offset)] = absence["absence_type"]
    return codes


def _is_stale(summary, totals):
    """Whether attendance or absences changed after the summary was calculated."""
    return any(
        getattr(summary, f"{view}_{part}_hours") != totals[view][part]
        for view in ("actual", "adjusted")
        for part in HOUR_PARTS
    ) or any(
        getattr(summary, field) != totals["absences"][code]
        for code, field in ABSENCE_DAY_FIELDS.items()
    )


def _build_row(employee, days, segments, absences, summary):
    adjustment = _get_adjustment(summary)
    use_adjusted = _uses_adjusted_hours(summary, adjustment)
    actual_by_date = _actual_by_date(segments)
    deductions = _deductions_by_date(adjustment)
    codes = _absence_codes_by_date(absences, days[0]["date"], days[-1]["date"])

    cells = []
    for day in days:
        date = day["date"]
        is_employed = employee.hire_date <= date and (
            employee.termination_date is None or date <= employee.termination_date
        )
        actual = actual_by_date.get(date) or _zero_breakdown()
        deducted = deductions.get(date) or _zero_breakdown()
        # Clamping only matters for stale summaries, whose lines may exceed the
        # hours left after a later attendance correction.
        adjusted = {
            part: max(ZERO_HOURS, _hours(actual[part] - deducted[part]))
            for part in HOUR_PARTS
        }
        display = adjusted if use_adjusted else actual
        cells.append(
            {
                "date": date,
                "is_employed": is_employed,
                "absence_code": codes.get(date) if is_employed else None,
                "actual": actual,
                "adjusted": adjusted,
                "display": display,
                "display_hours": display["total"],
            }
        )

    totals = {view: _sum_breakdowns(cell[view] for cell in cells) for view in VIEWS}
    totals["absences"] = {
        code: sum(cell["absence_code"] == code for cell in cells)
        for code in ABSENCE_CODES
    }
    # A DRAFT summary only holds placeholder zeros until it is calculated.
    is_calculated = (
        summary is not None and summary.status != EmployeeWorkHours.Status.DRAFT
    )
    for field in SUMMARY_FIELDS:
        totals[field] = getattr(summary, field) if is_calculated else None

    return {
        "employee": employee,
        "work_hours": summary.pk if summary is not None else None,
        "status": summary.status if summary is not None else None,
        "adjustment_status": adjustment.status if adjustment is not None else None,
        "display_source": "adjusted" if use_adjusted else "actual",
        "is_calculated": is_calculated,
        "is_stale": is_calculated and _is_stale(summary, totals),
        "under_norm": summary.under_norm if is_calculated else None,
        "night_deducted": summary.night_deducted if is_calculated else None,
        "cells": cells,
        "totals": totals,
    }


def build_tabel_matrix(employees, *, period_start, period_end):
    """Daily tabel rows for already scoped employees, in a fixed query count."""
    employees = list(employees)
    days = get_calendar_days(period_start, period_end)
    period = (employees, period_start, period_end)
    segments = get_segments_by_employee(*period)
    absences = get_approved_absences_by_employee(*period)
    summaries = get_work_hours_by_employee(*period)
    return {
        "period_start": period_start,
        "period_end": period_end,
        "days": days,
        "rows": [
            _build_row(
                employee,
                days,
                segments.get(employee.pk, ()),
                absences.get(employee.pk, ()),
                summaries.get(employee.pk),
            )
            for employee in employees
        ],
    }


def build_employee_report(employee, *, period_start, period_end):
    matrix = build_tabel_matrix(
        [employee], period_start=period_start, period_end=period_end
    )
    matrix["report"] = matrix.pop("rows")[0]
    return matrix


def aggregate_rows(rows):
    """Add up employee rows using exactly the per-employee metrics."""
    totals = [row["totals"] for row in rows]
    result = {view: _sum_breakdowns(item[view] for item in totals) for view in VIEWS}
    result["absences"] = {
        code: sum(item["absences"][code] for item in totals) for code in ABSENCE_CODES
    }
    for field in SUMMARY_FIELDS:
        result[field] = _sum_known(item[field] for item in totals)
    return {
        "employee_count": len(rows),
        "calculated_count": sum(row["is_calculated"] for row in rows),
        "stale_count": sum(row["is_stale"] for row in rows),
        "totals": result,
    }


def _summarize(matrix, get_group):
    grouped = {}
    for row in matrix["rows"]:
        group = get_group(row["employee"])
        key = tuple(item.pk if item is not None else None for item in group.values())
        grouped.setdefault(key, (group, []))[1].append(row)
    return {
        "period_start": matrix["period_start"],
        "period_end": matrix["period_end"],
        "results": [
            {**group, **aggregate_rows(rows)} for group, rows in grouped.values()
        ],
        "overall": aggregate_rows(matrix["rows"]),
    }


def summarize_departments(matrix):
    return _summarize(matrix, lambda employee: {"department": employee.department})


def summarize_teams(matrix):
    """Per-team totals; employees without a team form a null-team group."""
    return _summarize(
        matrix,
        lambda employee: {"department": employee.department, "team": employee.team},
    )
