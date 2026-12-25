from django.contrib import admin

from .models import Employee, Position


@admin.register(Position)
class PositionAdmin(admin.ModelAdmin):
    ordering = ("id",)
    list_display = ("id", "name", "code", "meal_break_exempt", "is_active")
    list_filter = ("meal_break_exempt", "is_active")
    search_fields = ("name", "code")


@admin.register(Employee)
class EmployeeAdmin(admin.ModelAdmin):
    ordering = ("id",)
    list_display = (
        "id",
        "employee_no",
        "user",
        "department",
        "team",
        "position",
        "work_regime",
        "hire_date",
        "termination_date",
        "is_active",
    )
    list_filter = ("department", "team", "position", "work_regime", "is_active")
    search_fields = ("employee_no", "user__email")
    raw_id_fields = ("user", "department", "team", "position")
