from django.contrib import admin

from .models import Team


@admin.register(Team)
class TeamAdmin(admin.ModelAdmin):
    ordering = ("id",)
    list_display = ("id", "name", "department", "lead", "is_active", "created_at")
    list_filter = ("is_active", "department")
    search_fields = ("name",)
    raw_id_fields = ("department", "lead")
