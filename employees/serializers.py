from rest_framework import serializers

from .models import Employee, Position


class PositionSerializer(serializers.ModelSerializer):
    class Meta:
        model = Position
        fields = ("id", "name", "code", "meal_break_exempt", "is_active")
        read_only_fields = ("id",)

    def validate_code(self, value):
        if not value:
            return None
        return value


class EmployeeSerializer(serializers.ModelSerializer):
    class Meta:
        model = Employee
        fields = (
            "id",
            "user",
            "employee_no",
            "department",
            "team",
            "position",
            "work_regime",
            "hire_date",
            "termination_date",
            "is_active",
            "created_at",
        )
        read_only_fields = ("id", "created_at")

    def validate(self, attrs):
        instance = self.instance
        department = attrs.get(
            "department", instance.department if instance else None
        )
        team = attrs.get("team", instance.team if instance else None)
        if (
            department is not None
            and team is not None
            and team.department_id != department.pk
        ):
            raise serializers.ValidationError(
                {
                    "team": "Employee team must belong to the employee's department."
                }
            )

        hire_date = attrs.get(
            "hire_date", instance.hire_date if instance else None
        )
        termination_date = attrs.get(
            "termination_date",
            instance.termination_date if instance else None,
        )
        if (
            hire_date is not None
            and termination_date is not None
            and termination_date < hire_date
        ):
            raise serializers.ValidationError(
                {
                    "termination_date": (
                        "Termination date cannot be earlier than hire date."
                    )
                }
            )
        return attrs
