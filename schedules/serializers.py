from decimal import Decimal

from rest_framework import serializers

from employees.models import Employee
from shifts.models import ShiftType

from .models import CalendarDay, ShiftAssignment
from .services import (
    ScheduleValidationError,
    create_shift_assignment,
    update_shift_assignment,
    validate_assignment_planned_hours,
    validate_assignment_window,
)


class CalendarDaySerializer(serializers.ModelSerializer):
    class Meta:
        model = CalendarDay
        fields = (
            "id",
            "date",
            "day_type",
            "name",
            "is_pre_holiday",
            "is_active",
        )
        read_only_fields = ("id",)


class ShiftAssignmentSerializer(serializers.ModelSerializer):
    planned_hours = serializers.DecimalField(
        max_digits=6, decimal_places=2, required=False
    )

    class Meta:
        model = ShiftAssignment
        fields = (
            "id",
            "employee",
            "shift_type",
            "work_date",
            "planned_hours",
            "status",
            "created_at",
        )
        read_only_fields = ("id", "created_at")

    def validate(self, attrs):
        instance = self.instance
        employee = attrs.get(
            "employee", instance.employee if instance else None
        )
        work_date = attrs.get(
            "work_date", instance.work_date if instance else None
        )
        planned_hours = attrs.get(
            "planned_hours",
            instance.planned_hours if instance else None,
        )
        try:
            validate_assignment_window(employee=employee, work_date=work_date)
            validate_assignment_planned_hours(planned_hours)
        except ScheduleValidationError as exc:
            raise serializers.ValidationError(
                {exc.field or "non_field_errors": [str(exc)]}
            )
        return attrs

    def create(self, validated_data):
        try:
            return create_shift_assignment(**validated_data)
        except ScheduleValidationError as exc:
            raise serializers.ValidationError(
                {exc.field or "non_field_errors": [str(exc)]}
            )

    def update(self, instance, validated_data):
        try:
            return update_shift_assignment(instance, **validated_data)
        except ScheduleValidationError as exc:
            raise serializers.ValidationError(
                {exc.field or "non_field_errors": [str(exc)]}
            )


class BulkShiftAssignmentItemSerializer(serializers.Serializer):
    employee = serializers.PrimaryKeyRelatedField(
        queryset=Employee.objects.all()
    )
    shift_type = serializers.PrimaryKeyRelatedField(
        queryset=ShiftType.objects.all()
    )
    work_date = serializers.DateField()
    planned_hours = serializers.DecimalField(
        max_digits=6,
        decimal_places=2,
        required=False,
        allow_null=True,
        min_value=Decimal("0.00"),
    )
    status = serializers.ChoiceField(
        choices=ShiftAssignment.Status.choices,
        default=ShiftAssignment.Status.PLANNED,
    )

    def validate(self, attrs):
        employee = attrs.get("employee")
        work_date = attrs.get("work_date")
        try:
            validate_assignment_window(employee=employee, work_date=work_date)
            validate_assignment_planned_hours(attrs.get("planned_hours"))
        except ScheduleValidationError as exc:
            raise serializers.ValidationError(
                {exc.field or "non_field_errors": [str(exc)]}
            )
        return attrs


class BulkShiftAssignmentSerializer(serializers.Serializer):
    assignments = BulkShiftAssignmentItemSerializer(many=True)
