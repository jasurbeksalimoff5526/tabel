from django.contrib import admin

from .models import CalendarDay, ShiftAssignment


@admin.register(CalendarDay)
class CalendarDayAdmin(admin.ModelAdmin):
    ordering = ("date",)
    list_display = (
        "id",
        "date",
        "day_type",
        "name",
        "is_pre_holiday",
        "is_active",
    )
    list_filter = ("day_type", "is_pre_holiday", "is_active")
    search_fields = ("name",)


@admin.register(ShiftAssignment)
class ShiftAssignmentAdmin(admin.ModelAdmin):
    ordering = ("work_date", "id")
    list_display = (
        "id",
        "employee",
        "shift_type",
        "work_date",
        "planned_hours",
        "status",
        "created_at",
    )
    list_filter = ("status", "shift_type", "work_date")
    search_fields = ("employee__employee_no",)
    raw_id_fields = ("employee", "shift_type")
