from django.contrib import admin

from .models import ShiftType


@admin.register(ShiftType)
class ShiftTypeAdmin(admin.ModelAdmin):
    ordering = ("id",)
    list_display = (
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
    )
    list_filter = ("kind", "crosses_midnight", "is_active")
    search_fields = ("name", "code")
