from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models


class NormPeriod(models.Model):
    class Scope(models.TextChoices):
        GLOBAL = "GLOBAL", "Global"
        DEPARTMENT = "DEPARTMENT", "Department"
        TEAM = "TEAM", "Team"
        EMPLOYEE = "EMPLOYEE", "Employee"

    period_start = models.DateField()
    period_end = models.DateField()
    scope = models.CharField(max_length=12, choices=Scope.choices)
    department = models.ForeignKey(
        "departments.Department",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="norm_periods",
    )
    team = models.ForeignKey(
        "teams.Team",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="norm_periods",
    )
    employee = models.ForeignKey(
        "employees.Employee",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="norm_periods",
    )
    norm_hours = models.DecimalField(
        max_digits=6,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["period_start", "period_end", "scope", "id"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(period_end__gte=models.F("period_start")),
                name="norm_period_end_not_before_start",
            ),
            models.CheckConstraint(
                condition=models.Q(norm_hours__gte=0),
                name="norm_period_hours_non_negative",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(scope="GLOBAL")
                    & models.Q(department__isnull=True)
                    & models.Q(team__isnull=True)
                    & models.Q(employee__isnull=True)
                )
                | (
                    models.Q(scope="DEPARTMENT")
                    & models.Q(department__isnull=False)
                    & models.Q(team__isnull=True)
                    & models.Q(employee__isnull=True)
                )
                | (
                    models.Q(scope="TEAM")
                    & models.Q(department__isnull=True)
                    & models.Q(team__isnull=False)
                    & models.Q(employee__isnull=True)
                )
                | (
                    models.Q(scope="EMPLOYEE")
                    & models.Q(department__isnull=True)
                    & models.Q(team__isnull=True)
                    & models.Q(employee__isnull=False)
                ),
                name="norm_period_scope_target_valid",
            ),
            models.UniqueConstraint(
                fields=["period_start", "period_end"],
                condition=models.Q(scope="GLOBAL"),
                name="norm_period_global_dates_unique",
            ),
            models.UniqueConstraint(
                fields=["department", "period_start", "period_end"],
                condition=models.Q(scope="DEPARTMENT"),
                name="norm_period_department_dates_unique",
            ),
            models.UniqueConstraint(
                fields=["team", "period_start", "period_end"],
                condition=models.Q(scope="TEAM"),
                name="norm_period_team_dates_unique",
            ),
            models.UniqueConstraint(
                fields=["employee", "period_start", "period_end"],
                condition=models.Q(scope="EMPLOYEE"),
                name="norm_period_employee_dates_unique",
            ),
        ]
        indexes = [
            models.Index(
                fields=["scope", "period_start", "period_end"],
                name="norm_period_scope_dates_idx",
            ),
            models.Index(
                fields=["employee", "period_start", "period_end"],
                name="norm_period_employee_dates_idx",
            ),
        ]

    def __str__(self):
        return f"{self.scope} {self.period_start}–{self.period_end}"

    def clean(self):
        super().clean()
        targets = {
            self.Scope.GLOBAL: None,
            self.Scope.DEPARTMENT: "department_id",
            self.Scope.TEAM: "team_id",
            self.Scope.EMPLOYEE: "employee_id",
        }
        target_field = targets.get(self.scope)
        target_count = sum(
            value is not None
            for value in (self.department_id, self.team_id, self.employee_id)
        )
        if target_field is None and self.scope != self.Scope.GLOBAL:
            raise ValidationError({"scope": "Invalid norm period scope."})
        if target_field is None and target_count:
            raise ValidationError(
                {"scope": "Global scope cannot have a target."}
            )
        if target_field is not None and (
            target_count != 1 or getattr(self, target_field) is None
        ):
            raise ValidationError(
                {"scope": "Scope must have exactly its matching target."}
            )
        if self.period_start and self.period_end and self.period_end < self.period_start:
            raise ValidationError(
                {"period_end": "Period end cannot be earlier than period start."}
            )
        if self.period_start and self.period_end:
            queryset = NormPeriod.objects.filter(
                scope=self.scope,
                period_start__lte=self.period_end,
                period_end__gte=self.period_start,
            )
            if target_field is not None:
                queryset = queryset.filter(**{target_field: getattr(self, target_field)})
            if self.pk:
                queryset = queryset.exclude(pk=self.pk)
            if queryset.exists():
                raise ValidationError(
                    {"period_start": "Norm period overlaps the same scope target."}
                )


class EmployeeWorkHours(models.Model):
    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Draft"
        CALCULATED = "CALCULATED", "Calculated"
        APPROVED = "APPROVED", "Approved"
        LOCKED = "LOCKED", "Locked"

    employee = models.ForeignKey(
        "employees.Employee",
        on_delete=models.PROTECT,
        related_name="work_hour_summaries",
    )
    period_start = models.DateField()
    period_end = models.DateField()
    effective_norm_period = models.ForeignKey(
        NormPeriod,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="applied_work_hour_summaries",
    )
    individual_norm_hours = models.DecimalField(
        max_digits=6, decimal_places=2, default=Decimal("0.00")
    )
    effective_norm_hours = models.DecimalField(
        max_digits=6, decimal_places=2, default=Decimal("0.00")
    )
    actual_total_hours = models.DecimalField(
        max_digits=6, decimal_places=2, default=Decimal("0.00")
    )
    actual_day_hours = models.DecimalField(
        max_digits=6, decimal_places=2, default=Decimal("0.00")
    )
    actual_evening_hours = models.DecimalField(
        max_digits=6, decimal_places=2, default=Decimal("0.00")
    )
    actual_night_hours = models.DecimalField(
        max_digits=6, decimal_places=2, default=Decimal("0.00")
    )
    actual_holiday_hours = models.DecimalField(
        max_digits=6, decimal_places=2, default=Decimal("0.00")
    )
    adjusted_total_hours = models.DecimalField(
        max_digits=6, decimal_places=2, default=Decimal("0.00")
    )
    adjusted_day_hours = models.DecimalField(
        max_digits=6, decimal_places=2, default=Decimal("0.00")
    )
    adjusted_evening_hours = models.DecimalField(
        max_digits=6, decimal_places=2, default=Decimal("0.00")
    )
    adjusted_night_hours = models.DecimalField(
        max_digits=6, decimal_places=2, default=Decimal("0.00")
    )
    adjusted_holiday_hours = models.DecimalField(
        max_digits=6, decimal_places=2, default=Decimal("0.00")
    )
    deficit_hours = models.DecimalField(
        max_digits=6, decimal_places=2, default=Decimal("0.00")
    )
    excess_hours = models.DecimalField(
        max_digits=6, decimal_places=2, default=Decimal("0.00")
    )
    unabsorbed_excess_hours = models.DecimalField(
        max_digits=6, decimal_places=2, default=Decimal("0.00")
    )
    under_norm = models.BooleanField(default=False)
    night_deducted = models.BooleanField(default=False)
    work_period_days = models.PositiveIntegerField(default=0)
    rest_days = models.PositiveIntegerField(default=0)
    vacation_days = models.PositiveIntegerField(default=0)
    maternity_days = models.PositiveIntegerField(default=0)
    sick_leave_days = models.PositiveIntegerField(default=0)
    other_excused_days = models.PositiveIntegerField(default=0)
    unexcused_days = models.PositiveIntegerField(default=0)
    admin_leave_days = models.PositiveIntegerField(default=0)
    status = models.CharField(
        max_length=10,
        choices=Status.choices,
        default=Status.DRAFT,
    )
    calculated_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="approved_work_hour_summaries",
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    locked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="locked_work_hour_summaries",
    )
    locked_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-period_end", "employee_id", "id"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(period_end__gte=models.F("period_start")),
                name="work_hours_end_not_before_start",
            ),
            models.UniqueConstraint(
                fields=["employee", "period_start", "period_end"],
                name="work_hours_employee_period_unique",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(individual_norm_hours__gte=0)
                    & models.Q(effective_norm_hours__gte=0)
                    & models.Q(actual_total_hours__gte=0)
                    & models.Q(actual_day_hours__gte=0)
                    & models.Q(actual_evening_hours__gte=0)
                    & models.Q(actual_night_hours__gte=0)
                    & models.Q(actual_holiday_hours__gte=0)
                    & models.Q(adjusted_total_hours__gte=0)
                    & models.Q(adjusted_day_hours__gte=0)
                    & models.Q(adjusted_evening_hours__gte=0)
                    & models.Q(adjusted_night_hours__gte=0)
                    & models.Q(adjusted_holiday_hours__gte=0)
                    & models.Q(deficit_hours__gte=0)
                    & models.Q(excess_hours__gte=0)
                    & models.Q(unabsorbed_excess_hours__gte=0)
                ),
                name="work_hours_values_non_negative",
            ),
        ]
        indexes = [
            models.Index(
                fields=["employee", "period_start", "period_end"],
                name="work_hours_employee_period_idx",
            ),
            models.Index(
                fields=["period_end", "status"],
                name="work_hours_period_status_idx",
            ),
        ]

    def __str__(self):
        return f"{self.employee_id} {self.period_start}–{self.period_end}"


class NormAdjustment(models.Model):
    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Draft"
        APPLIED = "APPLIED", "Applied"

    class Mode(models.TextChoices):
        AUTO = "AUTO", "Automatic"
        MANUAL = "MANUAL", "Manual"

    work_hours = models.OneToOneField(
        EmployeeWorkHours,
        on_delete=models.CASCADE,
        related_name="norm_adjustment",
    )
    status = models.CharField(
        max_length=10,
        choices=Status.choices,
        default=Status.DRAFT,
    )
    mode = models.CharField(
        max_length=10,
        choices=Mode.choices,
        default=Mode.AUTO,
    )
    min_retained_hours = models.DecimalField(
        max_digits=6, decimal_places=2, default=Decimal("1.00")
    )
    excess_hours = models.DecimalField(
        max_digits=6, decimal_places=2, default=Decimal("0.00")
    )
    deducted_hours = models.DecimalField(
        max_digits=6, decimal_places=2, default=Decimal("0.00")
    )
    unabsorbed_excess_hours = models.DecimalField(
        max_digits=6, decimal_places=2, default=Decimal("0.00")
    )
    allow_holiday_deduction = models.BooleanField(default=False)
    applied_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="applied_norm_adjustments",
    )
    applied_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(min_retained_hours__gte=0)
                    & models.Q(excess_hours__gte=0)
                    & models.Q(deducted_hours__gte=0)
                    & models.Q(unabsorbed_excess_hours__gte=0)
                ),
                name="norm_adjustment_hours_non_negative",
            ),
        ]

    def __str__(self):
        return f"{self.work_hours_id} {self.status}"


class NormAdjustmentLine(models.Model):
    adjustment = models.ForeignKey(
        NormAdjustment,
        on_delete=models.CASCADE,
        related_name="lines",
    )
    attendance_segment = models.ForeignKey(
        "attendance.AttendanceDaySegment",
        on_delete=models.PROTECT,
        related_name="norm_adjustment_lines",
    )
    segment_date = models.DateField()
    week_start = models.DateField()
    deducted_hours = models.DecimalField(
        max_digits=6, decimal_places=2, default=Decimal("0.00")
    )
    deducted_day_hours = models.DecimalField(
        max_digits=6, decimal_places=2, default=Decimal("0.00")
    )
    deducted_evening_hours = models.DecimalField(
        max_digits=6, decimal_places=2, default=Decimal("0.00")
    )
    deducted_night_hours = models.DecimalField(
        max_digits=6, decimal_places=2, default=Decimal("0.00")
    )
    deducted_holiday_hours = models.DecimalField(
        max_digits=6, decimal_places=2, default=Decimal("0.00")
    )
    night_deducted = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["week_start", "segment_date", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["adjustment", "attendance_segment"],
                name="norm_adjustment_line_segment_unique",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(deducted_hours__gte=0)
                    & models.Q(deducted_day_hours__gte=0)
                    & models.Q(deducted_evening_hours__gte=0)
                    & models.Q(deducted_night_hours__gte=0)
                    & models.Q(deducted_holiday_hours__gte=0)
                ),
                name="norm_adjustment_line_hours_non_negative",
            ),
        ]
        indexes = [
            models.Index(
                fields=["segment_date", "week_start"],
                name="norm_adjustment_line_dates_idx",
            ),
        ]

    def __str__(self):
        return f"{self.adjustment_id} {self.segment_date}"
