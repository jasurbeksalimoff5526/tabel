# Project Rules: Shift Time-Tracking & Norm Reconciliation API

## Stack
- Python, Django, Django REST Framework (DRF)
- PostgreSQL (primary database)
- Redis (caching + Celery broker/result backend)
- Celery (async bulk recalculations, period-end processing, report exports)

## Repo State
- Early stage: Django apps are already scaffolded with minimal or no code.
- ALWAYS inspect the existing directory/app tree first. Map all models, services, and endpoints to existing apps before proposing new ones.

## Domain & Core Business Logic
1. **Shift Tracking**: Track work hours for employees in a shift-based enterprise (day shifts, night shifts, etc.).
2. **Admin Norm Hours**: Admins set target norm hours per period (e.g., monthly).
3. **Dual-View Output (Mandatory)**: Reporting and API responses must always provide BOTH:
   - **Actual**: real worked hours.
   - **Adjusted**: hours reconciled to the admin norm.
4. **Norm Deduction Rule**:
   - When `actual_total > norm_hours`, compute `excess = actual_total - norm_hours`.
   - Deduct `excess` **strictly from day-shift hours** (preserve night-shift hours).
   - **Immutability**: Never overwrite raw actual shift records. Store or compute norm adjustments separately for full auditability.
   - **Precision**: Use `Decimal` or integer minutes for all hour calculations. Never use `float`.
   - **Edge Cases**: Explicitly identify and handle: `excess > total_day_hours`, `actual_total < norm_hours`, shifts crossing midnight, and retroactive norm updates.

## Architecture Standards
- Keep DRF views and serializers thin; place business logic in dedicated `services.py` / `selectors.py`.
- Enforce data integrity with PostgreSQL constraints, indexes, and `transaction.atomic()`.
- Use Celery for bulk/period recalculations and Redis for read-heavy summary caching with explicit invalidation rules.

## Workflow & Token-Efficiency Rules (Strict)
- **Zero fluff**: No greetings, filler, or obvious explanations. Use concise bullets, schemas, and tables.
- **Minimal repo scanning**: Inspect directory tree first. Skip `migrations/`, `__pycache__/`, `.venv/`, lockfiles, and static files unless strictly needed.
- **Plan before code**: Do NOT write implementation code until the architecture/plan is explicitly approved.
- **Scoped changes**: Once coding starts, work in small PR-sized steps. Output targeted diffs/files only; never reprint unchanged code.
- **Clarify blockers only**: If a business rule is ambiguous, ask concise numbered questions with recommended defaults.
