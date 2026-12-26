from decimal import Decimal

from rest_framework import serializers

from .models import ShiftType
from .services import (
    ShiftTypeValidationError,
    validate_shift_type,
    validate_shift_type_hours,
)


class ShiftTypeSerializer(serializers.ModelSerializer):
    class Meta:
        model = ShiftType
        fields = (
            "id",
            "name",
            "code",
            "kind",
            "start_time",
            "end_time",
            "crosses_midnight",
            "planned_hours",
            "default_break_hours",
            "is_active",
            "created_at",
        )
        read_only_fields = ("id", "created_at")

    def validate_code(self, value):
        if not value:
            return None
        return value

    def validate(self, attrs):
        instance = self.instance
        start_time = attrs.get(
            "start_time", instance.start_time if instance else None
        )
        end_time = attrs.get("end_time", instance.end_time if instance else None)
        crosses_midnight = attrs.get(
            "crosses_midnight",
            instance.crosses_midnight if instance else False,
        )
        planned_hours = attrs.get(
            "planned_hours", instance.planned_hours if instance else None
        )
        default_break_hours = attrs.get(
            "default_break_hours",
            instance.default_break_hours if instance else Decimal("0.00"),
        )
        try:
            validate_shift_type_hours(
                start_time=start_time,
                end_time=end_time,
                crosses_midnight=crosses_midnight,
                planned_hours=planned_hours,
                default_break_hours=default_break_hours,
            )
        except ShiftTypeValidationError as exc:
            raise serializers.ValidationError(
                {exc.field or "non_field_errors": [str(exc)]}
            )
        return attrs

    def create(self, validated_data):
        try:
            validate_shift_type(
                start_time=validated_data.get("start_time"),
                end_time=validated_data.get("end_time"),
                crosses_midnight=validated_data.get("crosses_midnight", False),
                planned_hours=validated_data.get("planned_hours"),
                default_break_hours=validated_data.get(
                    "default_break_hours", Decimal("0.00")
                ),
            )
        except ShiftTypeValidationError as exc:
            raise serializers.ValidationError(
                {exc.field or "non_field_errors": [str(exc)]}
            )
        return super().create(validated_data)
