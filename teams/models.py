from django.db import models


class Team(models.Model):
    name = models.CharField(max_length=255)
    department = models.ForeignKey(
        "departments.Department",
        on_delete=models.PROTECT,
        related_name="teams",
    )
    lead = models.ForeignKey(
        "employees.Employee",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="led_teams",
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(
                fields=["department", "name"],
                name="unique_team_name_per_department",
            ),
        ]

    def __str__(self):
        return self.name
