from datetime import date
from decimal import Decimal

from celery import shared_task

from employees.models import Employee

from .services import recalculate_work_hours_batch


@shared_task
def recalculate_work_hours_batch_task(employee_ids, period_start, period_end, min_retained_hours):
    employees = Employee.objects.filter(pk__in=employee_ids).order_by("pk")
    if employees.count() != len(set(employee_ids)):
        raise ValueError("One or more employees no longer exist.")
    summaries = recalculate_work_hours_batch(
        employees=employees,
        period_start=date.fromisoformat(period_start),
        period_end=date.fromisoformat(period_end),
        min_retained_hours=Decimal(min_retained_hours),
    )
    return [summary.pk for summary in summaries]
