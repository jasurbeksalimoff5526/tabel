from decimal import Decimal

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError
from rest_framework import serializers

from attendance.models import AttendanceDaySegment
from employees.models import Employee

from . import services
from .models import EmployeeWorkHours, NormAdjustment, NormAdjustmentLine, NormPeriod


def call_service(operation, *args, **kwargs):
    try:
        return operation(*args, **kwargs)
    except services.WorkHoursValidationError as exc:
        raise serializers.ValidationError(
            {exc.field or "non_field_errors": [str(exc)]}
        ) from exc
    except DjangoValidationError as exc:
        detail = exc.message_dict if hasattr(exc, "message_dict") else exc.messages
        raise serializers.ValidationError(detail) from exc
    except IntegrityError as exc:
        raise serializers.ValidationError(
            {"non_field_errors": ["The requested change conflicts with an existing record."]}
        ) from exc


class NormPeriodSerializer(serializers.ModelSerializer):
    class Meta:
        model = NormPeriod
        fields = (
            "id", "period_start", "period_end", "scope", "department", "team",
            "employee", "norm_hours", "created_at", "updated_at",
        )
        read_only_fields = ("id", "created_at", "updated_at")
        validators = []

    def create(self, validated_data):
        return call_service(services.create_norm_period, **validated_data)

    def update(self, instance, validated_data):
        return call_service(services.update_norm_period, instance, **validated_data)


class NormAdjustmentLineSerializer(serializers.ModelSerializer):
    class Meta:
        model = NormAdjustmentLine
        fields = (
            "id", "attendance_segment", "segment_date", "week_start",
            "deducted_hours", "deducted_day_hours", "deducted_evening_hours",
            "deducted_night_hours", "deducted_holiday_hours", "night_deducted",
        )
        read_only_fields = fields


class DeductionInputSerializer(serializers.Serializer):
    attendance_segment = serializers.PrimaryKeyRelatedField(
        queryset=AttendanceDaySegment.objects.all()
    )
    deducted_hours = serializers.DecimalField(
        max_digits=6, decimal_places=2, min_value=Decimal("0.00")
    )


class AutoAdjustmentInputSerializer(serializers.Serializer):
    min_retained_hours = serializers.DecimalField(
        max_digits=6, decimal_places=2, min_value=Decimal("0.01"),
        default=Decimal("1.00"),
    )


class ManualAdjustmentInputSerializer(AutoAdjustmentInputSerializer):
    deductions = DeductionInputSerializer(many=True)
    allow_holiday_deduction = serializers.BooleanField(default=False)


class CreateAutoAdjustmentInputSerializer(AutoAdjustmentInputSerializer):
    work_hours = serializers.PrimaryKeyRelatedField(queryset=EmployeeWorkHours.objects.all())


class CreateManualAdjustmentInputSerializer(ManualAdjustmentInputSerializer):
    work_hours = serializers.PrimaryKeyRelatedField(queryset=EmployeeWorkHours.objects.all())


class TransitionInputSerializer(serializers.Serializer):
    pass


class NormAdjustmentSerializer(serializers.ModelSerializer):
    work_hours = serializers.PrimaryKeyRelatedField(
        queryset=EmployeeWorkHours.objects.all()
    )
    lines = NormAdjustmentLineSerializer(many=True, read_only=True)
    deductions = DeductionInputSerializer(many=True, write_only=True, required=False)

    class Meta:
        model = NormAdjustment
        fields = (
            "id", "work_hours", "status", "mode", "min_retained_hours",
            "excess_hours", "deducted_hours", "unabsorbed_excess_hours",
            "allow_holiday_deduction", "applied_by", "applied_at", "lines",
            "deductions", "created_at", "updated_at",
        )
        read_only_fields = (
            "id", "status", "excess_hours", "deducted_hours",
            "unabsorbed_excess_hours", "applied_by", "applied_at",
            "created_at", "updated_at",
        )
        validators = []

    def validate(self, attrs):
        if self.instance and "work_hours" in attrs:
            if attrs["work_hours"].pk != self.instance.work_hours_id:
                raise serializers.ValidationError({"work_hours": ["Cannot change the summary."]})
        mode = attrs.get("mode", self.instance.mode if self.instance else NormAdjustment.Mode.AUTO)
        if mode == NormAdjustment.Mode.MANUAL and "deductions" not in attrs:
            raise serializers.ValidationError({"deductions": ["This field is required for manual adjustments."]})
        if mode == NormAdjustment.Mode.AUTO and "deductions" in attrs:
            raise serializers.ValidationError({"deductions": ["Use MANUAL mode for deductions."]})
        return attrs

    def _save_adjustment(self, work_hours, data):
        mode = data.get("mode", self.instance.mode if self.instance else NormAdjustment.Mode.AUTO)
        options = {"min_retained_hours": data.get("min_retained_hours", Decimal("1.00"))}
        if mode == NormAdjustment.Mode.MANUAL:
            return call_service(
                services.set_manual_norm_adjustment, work_hours,
                deductions=data["deductions"],
                allow_holiday_deduction=data.get("allow_holiday_deduction", False),
                **options,
            )
        return call_service(services.create_auto_norm_adjustment, work_hours, **options)

    def create(self, validated_data):
        return self._save_adjustment(validated_data["work_hours"], validated_data)

    def update(self, instance, validated_data):
        return self._save_adjustment(instance.work_hours, validated_data)


class HoursBreakdownSerializer(serializers.Serializer):
    total = serializers.DecimalField(max_digits=6, decimal_places=2, read_only=True)
    day = serializers.DecimalField(max_digits=6, decimal_places=2, read_only=True)
    evening = serializers.DecimalField(max_digits=6, decimal_places=2, read_only=True)
    night = serializers.DecimalField(max_digits=6, decimal_places=2, read_only=True)
    holiday = serializers.DecimalField(max_digits=6, decimal_places=2, read_only=True)


class EmployeeWorkHoursSerializer(serializers.ModelSerializer):
    actual = serializers.SerializerMethodField()
    adjusted = serializers.SerializerMethodField()
    norm_adjustment = NormAdjustmentSerializer(read_only=True)

    class Meta:
        model = EmployeeWorkHours
        fields = (
            "id", "employee", "period_start", "period_end", "effective_norm_period",
            "individual_norm_hours", "effective_norm_hours", "actual", "adjusted",
            "deficit_hours", "excess_hours", "unabsorbed_excess_hours", "under_norm",
            "night_deducted", "work_period_days", "rest_days", "vacation_days",
            "maternity_days", "sick_leave_days", "other_excused_days",
            "unexcused_days", "admin_leave_days", "status", "calculated_at",
            "approved_by", "approved_at", "locked_by", "locked_at",
            "norm_adjustment", "created_at", "updated_at",
        )
        read_only_fields = tuple(field for field in fields if field not in (
            "employee", "period_start", "period_end",
        ))
        validators = []

    def _breakdown(self, obj, prefix):
        return HoursBreakdownSerializer({
            name: getattr(obj, f"{prefix}_{name}_hours")
            for name in ("total", "day", "evening", "night", "holiday")
        }).data

    def get_actual(self, obj):
        return self._breakdown(obj, "actual")

    def get_adjusted(self, obj):
        return self._breakdown(obj, "adjusted")

    def create(self, validated_data):
        return call_service(services.create_employee_work_hours, **validated_data)

    def update(self, instance, validated_data):
        return call_service(services.update_employee_work_hours, instance, **validated_data)


class CalculateInputSerializer(AutoAdjustmentInputSerializer):
    employee = serializers.PrimaryKeyRelatedField(queryset=Employee.objects.all())
    period_start = serializers.DateField()
    period_end = serializers.DateField()

    def validate(self, attrs):
        if attrs["period_end"] < attrs["period_start"]:
            raise serializers.ValidationError({"period_end": ["Period end cannot be earlier than period start."]})
        return attrs


class CalculateBatchInputSerializer(AutoAdjustmentInputSerializer):
    employees = serializers.PrimaryKeyRelatedField(
        queryset=Employee.objects.all(), many=True, allow_empty=False
    )
    period_start = serializers.DateField()
    period_end = serializers.DateField()

    def validate(self, attrs):
        return CalculateInputSerializer.validate(self, attrs)

    def validate_employees(self, employees):
        if len({employee.pk for employee in employees}) != len(employees):
            raise serializers.ValidationError("Employees must be unique.")
        return employees
