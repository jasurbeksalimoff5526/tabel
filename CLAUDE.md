# Project Rules: Shift Time-Tracking & Norm Reconciliation API

## Stack
- Python, Django, Django REST Framework (DRF)
- PostgreSQL (primary database)
- Redis (caching + Celery broker/result backend)
- Celery (async bulk recalculations, period-end processing, report exports)
- SimpleJWT, drf-spectacular, django-filter, django-redis, pytest-django

## Repo State
- Early stage: Django apps scaffolded with minimal or no code.
- Apps: `accounts`, `attendance`, `departments`, `employees`, `reports`, `schedules`, `shifts`, `teams`, `work_hours`.
- ALWAYS inspect the existing directory/app tree first. Map all models, services, and endpoints to existing apps before proposing new ones.

## Domain & Core Business Logic (Finalized)

### 1. Unit of Measurement — Hours (`Decimal`), NOT Minutes
- Store and calculate ALL durations, norms, breaks, actuals, deductions, adjusted values in **hours** using `DecimalField(max_digits=6, decimal_places=2)` (e.g. `11.50`, `0.50`).
- Never use `float` or integer minutes.

### 2. Work Regimes, Shift Types, Evening/Night Breakdown & Meal Breaks
- `Employee.work_regime`:
  - `FIVE_DAY` (code `"15"`, office/managers, e.g. `08:00–17:00`): Mon–Fri = `8.00h` daily norm; Sat/Sun/Holiday = `0.00h`. No evening hours; rare night-duty flag (`8.00h` night).
  - `SHIFT` (code `"17"`, 40h/week shift workers): Mon–Fri = `7.00h`, Sat = `5.00h`, Sun/Holiday = `0.00h`.
- Time-of-day breakdown (required outputs): `total_hours`, `day_hours`, `evening_hours` (`20:00–22:00`), `night_hours` (`22:00–06:00`), `holiday_hours`.
- `Position` model in `employees` with `meal_break_exempt = BooleanField(default=False)` (1 exempt position has `0.00h` break).
- Meal breaks excluded from worked hours by default.
- **Day shift (`08:00–20:00`)**: standard `11.50h` (`0.50h` break; `0` evening, `0` night); exempt position `12.00h`.
- **Night shift (`20:00–08:00`, crosses midnight)**, split at `00:00 Asia/Tashkent` per calendar day:
  - Evening leg (`20:00–00:00`): `4.00h` total = `2.00h` evening + `2.00h` night.
  - Morning leg (`00:00–08:00`): standard (`1.00h` break inside night window) = `7.00h` (`5.00h` night + `2.00h` day); exempt (`0.00h` break) = `8.00h` (`6.00h` night + `2.00h` day).
  - Full night shift: standard `11.00h` (`2.00h` evening, `7.00h` night, `2.00h` day); exempt `12.00h` (`2.00h` evening, `8.00h` night, `2.00h` day).
- Snapshot `break_hours`, `worked_hours`, `evening_hours`, `night_hours` on `AttendanceRecord` at finalization (immutability).

### 3. Period-Boundary Midnight Split
- `AttendanceRecord` stays single and immutable (`started_at`, `ended_at`).
- For period/date attribution, any shift crossing `00:00 Asia/Tashkent` MUST split at `00:00` into each calendar date/period (e.g. `20:00–00:00` → ending month/day; `00:00–08:00` → next month/day), preserving evening/night/holiday leg values.

### 4. Calendar, Public Holidays, Pre-Holiday Shortening & Absences
- `CalendarDay` / `Holiday` model: `date` unique, `day_type` (`WORKDAY`/`SATURDAY`/`SUNDAY`/`HOLIDAY`), `is_pre_holiday` (or auto-derived when `date + 1 day` is `HOLIDAY`, including month-end → next month's 1st).
- `AbsenceRecord` (in `attendance`, per employee × date), 6 categories with legacy codes:
  - `VACATION` (`ot`/`от`), `MATERNITY` (`r`/`р`), `SICK_LEAVE` (`bl`/`б`), `OTHER_EXCUSED` (`u`/`g`/`j`), `UNEXCUSED` (`pr`/`пр`), `ADMIN_LEAVE` (`a`).
- **Holiday hours**: hours on a `HOLIDAY` date (via midnight-split legs) included in `actual_total_hours` AND tracked as `holiday_hours`.
- Summary day counts: employment calendar days (`work_period_days`), rest days (`rest_days`: Sat+Sun+Holiday for `"15"`, Sun+Holiday for `"17"`, excluding `VACATION` days), per-category absence counts.

### 5. Individual Norm Calculation + Admin Override
- `individual_norm_hours` per employee × period, automatically:
  - Dates limited to `[max(period_start, hire_date), min(period_end, termination_date)]`.
  - Per-day base norm by regime (`"15"`: Mon–Fri `8.00h`; `"17"`: Mon–Fri `7.00h`, Sat `5.00h`; Sun/Holiday `0.00h`).
  - Pre-holiday day (`date + 1` is `HOLIDAY`) with base norm > 0 → subtract `1.00h`.
  - Any of the 6 `AbsenceRecord` types on a date → that day contributes `0.00h`.
- Retain `NormPeriod` as optional admin override (precedence `EMPLOYEE > TEAM > DEPARTMENT > GLOBAL`); fallback to computed `individual_norm_hours`.

### 6. Norm-Adjustment Algorithm & Human Confirmation Workflow
- **Dual view (mandatory)**: always return BOTH `actual` (`total`, `day`, `evening`, `night`, `holiday`) and `adjusted`.
- **Under-norm**: `adjusted = actual` (no top-up), expose `deficit_hours` and `under_norm` flag.
- **Excess deduction (`actual_total > effective_norm`)**:
  - Distribute `excess_hours` evenly across weeks of the period (e.g. `20h` / 4 weeks → `~5h/week`), redistributing overflow.
  - Never zero out a worked day: configurable `min_retained_hours` per shift (default `Decimal("1.00")`).
  - Priority: (1) non-holiday `DAY` shifts first; (2) if excess remains, non-holiday `NIGHT` shifts last resort (flag `night_deducted`, never negative); (3) NEVER auto-deduct from `HOLIDAY` shifts — remainder stays as `unabsorbed_excess_hours`.
- **Draft → Apply / Manual Override**:
  - Algorithm generates `DRAFT` (`SUGGESTED`) `NormAdjustment` + `NormAdjustmentLine` breakdown.
  - Operator clicks **Apply** (`AUTO`) or manually edits per-day deductions (`MANUAL`, optional explicit `allow_holiday_deduction`) and confirms.
  - Track `status` (`DRAFT`/`APPLIED`), `mode` (`AUTO`/`MANUAL`), `applied_by`, `applied_at`, `allow_holiday_deduction`.

### 7. Scope, Statuses & Schema Fixes
- Only `APPROVED`, non-superseded attendance records count.
- Drop `TeamMember`: one employee belongs to one team via `Employee.team` FK directly.
- `reports` exports support A4 landscape printable tables (XLSX/PDF/DOCX) alongside CSV.

### Invariants & Immutability
- Never overwrite raw actual shift records; corrections create a superseding record. Store norm adjustments separately for full auditability.
- Ensure `Decimal` precision everywhere; no `float`.

## Architecture Standards
- Keep DRF views and serializers thin; place business logic in dedicated `services.py` / `selectors.py`.
- Enforce data integrity with PostgreSQL constraints, indexes, and `transaction.atomic()`.
- Use Celery for bulk/period recalculations and Redis for read-heavy summary caching with explicit invalidation (`transaction.on_commit`).

## Workflow & Token-Efficiency Rules (Strict)
- **Zero fluff**: No greetings, filler, or obvious explanations. Use concise bullets, schemas, and tables.
- **Minimal repo scanning**: Inspect directory tree first. Skip `migrations/`, `__pycache__/`, `.venv/`, lockfiles, and static files unless strictly needed.
- **Plan before code**: Do NOT write implementation code until the architecture/plan is explicitly approved.
- **Scoped changes**: Once coding starts, work in small PR-sized steps. Output targeted diffs/files only; never reprint unchanged code.
- **Clarify blockers only**: If a business rule is ambiguous, ask concise numbered questions with recommended defaults.
