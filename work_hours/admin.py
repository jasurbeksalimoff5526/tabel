from django.contrib import admin

from .models import EmployeeWorkHours, NormAdjustment, NormAdjustmentLine, NormPeriod


class NormAdjustmentLineInline(admin.TabularInline):
    model = NormAdjustmentLine
    extra = 0
    readonly_fields = (
        "attendance_segment",
        "segment_date",
        "week_start",
        "deducted_hours",
        "deducted_day_hours",
        "deducted_evening_hours",
        "deducted_night_hours",
        "deducted_holiday_hours",
        "night_deducted",
    )
    can_delete = False


class NormAdjustmentInline(admin.StackedInline):
    model = NormAdjustment
    extra = 0
    can_delete = False
    readonly_fields = ("created_at", "updated_at", "applied_at")
    show_change_link = True


@admin.register(NormPeriod)
class NormPeriodAdmin(admin.ModelAdmin):
    ordering = ("period_start", "period_end", "scope")
    list_display = (
        "id",
        "period_start",
        "period_end",
        "scope",
        "department",
        "team",
        "employee",
        "norm_hours",
    )
    list_filter = ("scope", "period_start", "period_end")
    search_fields = ("employee__employee_no", "department__name", "team__name")
    raw_id_fields = ("department", "team", "employee")


@admin.register(EmployeeWorkHours)
class EmployeeWorkHoursAdmin(admin.ModelAdmin):
    ordering = ("-period_end", "employee")
    list_display = (
        "id",
        "employee",
        "period_start",
        "period_end",
        "individual_norm_hours",
        "effective_norm_hours",
        "actual_total_hours",
        "adjusted_total_hours",
        "deficit_hours",
        "unabsorbed_excess_hours",
        "status",
    )
    list_filter = ("status", "period_start", "period_end", "under_norm")
    search_fields = ("employee__employee_no", "employee__user__email")
    raw_id_fields = (
        "employee",
        "effective_norm_period",
        "approved_by",
        "locked_by",
    )
    inlines = (NormAdjustmentInline,)


@admin.register(NormAdjustment)
class NormAdjustmentAdmin(admin.ModelAdmin):
    ordering = ("-created_at",)
    list_display = (
        "id",
        "work_hours",
        "status",
        "mode",
        "excess_hours",
        "deducted_hours",
        "unabsorbed_excess_hours",
        "allow_holiday_deduction",
        "applied_at",
    )
    list_filter = ("status", "mode", "allow_holiday_deduction")
    search_fields = (
        "work_hours__employee__employee_no",
        "work_hours__employee__user__email",
    )
    raw_id_fields = ("work_hours", "applied_by")
    inlines = (NormAdjustmentLineInline,)


@admin.register(NormAdjustmentLine)
class NormAdjustmentLineAdmin(admin.ModelAdmin):
    ordering = ("week_start", "segment_date")
    list_display = (
        "id",
        "adjustment",
        "attendance_segment",
        "segment_date",
        "week_start",
        "deducted_hours",
        "night_deducted",
    )
    list_filter = ("week_start", "segment_date", "night_deducted")
    raw_id_fields = ("adjustment", "attendance_segment")
