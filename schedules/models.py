from decimal import Decimal

from django.db import models


class CalendarDay(models.Model):
    class DayType(models.TextChoices):
        WORKDAY = "WORKDAY", "Workday"
        SATURDAY = "SATURDAY", "Saturday"
        SUNDAY = "SUNDAY", "Sunday"
        HOLIDAY = "HOLIDAY", "Holiday"

    date = models.DateField(unique=True)
    day_type = models.CharField(max_length=10, choices=DayType.choices)
    name = models.CharField(max_length=150, blank=True)
    is_pre_holiday = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["date"]

    def __str__(self):
        return f"{self.date} ({self.day_type})"


class ShiftAssignment(models.Model):
    class Status(models.TextChoices):
        PLANNED = "PLANNED", "Planned"
        CONFIRMED = "CONFIRMED", "Confirmed"
        CANCELLED = "CANCELLED", "Cancelled"

    employee = models.ForeignKey(
        "employees.Employee",
        on_delete=models.PROTECT,
        related_name="shift_assignments",
    )
    shift_type = models.ForeignKey(
        "shifts.ShiftType",
        on_delete=models.PROTECT,
        related_name="assignments",
    )
    work_date = models.DateField()
    planned_hours = models.DecimalField(max_digits=6, decimal_places=2)
    status = models.CharField(
        max_length=10, choices=Status.choices, default=Status.PLANNED
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["work_date", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["employee", "work_date"],
                condition=~models.Q(status="CANCELLED"),
                name="unique_active_shift_assignment_per_employee_date",
            ),
            models.CheckConstraint(
                condition=models.Q(planned_hours__gte=0),
                name="shift_assignment_planned_hours_non_negative",
            ),
        ]
        indexes = [
            models.Index(
                fields=["work_date", "shift_type"],
                name="shift_assign_date_type_idx",
            ),
            models.Index(
                fields=["employee", "work_date"],
                name="shift_assign_emp_date_idx",
            ),
        ]

    def __str__(self):
        return f"{self.employee_id} {self.work_date} {self.shift_type_id}"

    def save(self, *args, **kwargs):
        if self.planned_hours is None:
            from shifts.services import get_effective_break_and_planned_hours

            _, self.planned_hours = get_effective_break_and_planned_hours(
                self.shift_type, self.employee
            )
        super().save(*args, **kwargs)
