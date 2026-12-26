from decimal import Decimal

from django.db import models


class ShiftType(models.Model):
    class Kind(models.TextChoices):
        DAY = "DAY", "Day"
        NIGHT = "NIGHT", "Night"

    name = models.CharField(max_length=150, unique=True)
    code = models.CharField(max_length=50, unique=True, null=True, blank=True)
    kind = models.CharField(max_length=10, choices=Kind.choices)
    start_time = models.TimeField()
    end_time = models.TimeField()
    crosses_midnight = models.BooleanField(default=False)
    planned_hours = models.DecimalField(max_digits=6, decimal_places=2)
    default_break_hours = models.DecimalField(
        max_digits=6, decimal_places=2, default=Decimal("0.00")
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(planned_hours__gte=0),
                name="shift_type_planned_hours_non_negative",
            ),
            models.CheckConstraint(
                condition=models.Q(default_break_hours__gte=0),
                name="shift_type_default_break_hours_non_negative",
            ),
        ]

    def __str__(self):
        return self.name
