from django.contrib import admin

from .models import Department


@admin.register(Department)
class DepartmentAdmin(admin.ModelAdmin):
    ordering = ("id",)
    list_display = ("id", "name", "code", "parent", "is_active", "created_at")
    list_filter = ("is_active",)
    search_fields = ("name", "code")
    raw_id_fields = ("parent",)
