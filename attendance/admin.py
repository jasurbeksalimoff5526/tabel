from django.contrib import admin

from .models import AbsenceRecord, AttendanceDaySegment, AttendanceRecord


class AttendanceDaySegmentInline(admin.TabularInline):
    model = AttendanceDaySegment
    extra = 0
    readonly_fields = (
        "segment_date",
        "worked_hours",
        "day_hours",
        "evening_hours",
        "night_hours",
        "holiday_hours",
    )
    can_delete = False


@admin.register(AttendanceRecord)
class AttendanceRecordAdmin(admin.ModelAdmin):
    ordering = ("-work_date", "-check_in")
    list_display = (
        "id",
        "employee",
        "shift_type",
        "work_date",
        "check_in",
        "check_out",
        "worked_hours",
        "holiday_hours",
        "status",
    )
    list_filter = ("status", "shift_type", "work_date")
    search_fields = ("employee__employee_no", "employee__user__email")
    raw_id_fields = ("employee", "shift_assignment", "shift_type")
    inlines = (AttendanceDaySegmentInline,)


@admin.register(AbsenceRecord)
class AbsenceRecordAdmin(admin.ModelAdmin):
    ordering = ("-start_date", "-id")
    list_display = (
        "id",
        "employee",
        "absence_type",
        "start_date",
        "end_date",
        "status",
        "approved_by",
    )
    list_filter = ("absence_type", "status", "start_date")
    search_fields = ("employee__employee_no", "employee__user__email", "reason")
    raw_id_fields = ("employee", "approved_by")
