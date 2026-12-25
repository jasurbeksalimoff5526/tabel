from django.conf import settings
from django.db import models


class Position(models.Model):
    name = models.CharField(max_length=255, unique=True)
    code = models.CharField(max_length=50, unique=True, null=True, blank=True)
    meal_break_exempt = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["id"]

    def __str__(self):
        return self.name


class Employee(models.Model):
    class WorkRegime(models.TextChoices):
        FIVE_DAY = "15", "Five-day"
        SHIFT = "17", "Shift"

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="employee_profile",
    )
    employee_no = models.CharField(max_length=50, unique=True)
    department = models.ForeignKey(
        "departments.Department",
        on_delete=models.PROTECT,
        related_name="employees",
    )
    team = models.ForeignKey(
        "teams.Team",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="employees",
    )
    position = models.ForeignKey(
        Position,
        on_delete=models.PROTECT,
        related_name="employees",
    )
    work_regime = models.CharField(
        max_length=2,
        choices=WorkRegime.choices,
        default=WorkRegime.SHIFT,
    )
    hire_date = models.DateField()
    termination_date = models.DateField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(termination_date__isnull=True)
                | models.Q(termination_date__gte=models.F("hire_date")),
                name="employee_termination_not_before_hire",
            ),
        ]
        indexes = [
            models.Index(fields=["department", "is_active"], name="emp_dept_active_idx"),
            models.Index(fields=["team", "is_active"], name="emp_team_active_idx"),
            models.Index(
                fields=["work_regime", "is_active"], name="emp_regime_active_idx"
            ),
        ]

    def __str__(self):
        return f"{self.employee_no} ({self.user})"
