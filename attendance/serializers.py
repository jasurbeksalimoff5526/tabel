from decimal import Decimal

from rest_framework import serializers

from .models import AbsenceRecord, AttendanceDaySegment, AttendanceRecord
from .services import (
    AttendanceValidationError,
    create_absence,
    record_attendance,
    update_absence,
    update_attendance,
)


def as_serializer_error(exc):
    return serializers.ValidationError({exc.field or "non_field_errors": [str(exc)]})


class AttendanceDaySegmentSerializer(serializers.ModelSerializer):
    class Meta:
        model = AttendanceDaySegment
        fields = (
            "segment_date", "worked_hours", "day_hours", "evening_hours",
            "night_hours", "holiday_hours",
        )
        read_only_fields = fields


class AttendanceRecordSerializer(serializers.ModelSerializer):
    day_segments = AttendanceDaySegmentSerializer(many=True, read_only=True)
    break_hours = serializers.DecimalField(
        max_digits=6, decimal_places=2, min_value=Decimal("0.00"), required=False
    )

    class Meta:
        model = AttendanceRecord
        fields = (
            "id", "employee", "supersedes", "shift_assignment", "shift_type", "work_date",
            "check_in", "check_out", "break_hours", "worked_hours", "day_hours",
            "evening_hours", "night_hours", "holiday_hours", "status", "notes",
            "day_segments", "created_at", "updated_at",
        )
        read_only_fields = (
            "id", "supersedes", "worked_hours", "day_hours", "evening_hours", "night_hours",
            "holiday_hours", "created_at", "updated_at",
        )
        validators = []

    def create(self, validated_data):
        try:
            return record_attendance(**validated_data)
        except AttendanceValidationError as exc:
            raise as_serializer_error(exc) from exc

    def update(self, instance, validated_data):
        try:
            return update_attendance(instance, **validated_data)
        except AttendanceValidationError as exc:
            raise as_serializer_error(exc) from exc


class AbsenceRecordSerializer(serializers.ModelSerializer):
    class Meta:
        model = AbsenceRecord
        fields = (
            "id", "employee", "absence_type", "start_date", "end_date",
            "status", "reason", "approved_by", "created_at", "updated_at",
        )
        read_only_fields = ("id", "status", "approved_by", "created_at", "updated_at")

    def create(self, validated_data):
        try:
            return create_absence(**validated_data)
        except AttendanceValidationError as exc:
            raise as_serializer_error(exc) from exc

    def update(self, instance, validated_data):
        try:
            return update_absence(instance, **validated_data)
        except AttendanceValidationError as exc:
            raise as_serializer_error(exc) from exc
