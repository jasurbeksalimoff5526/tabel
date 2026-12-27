from django.apps import AppConfig


class WorkHoursConfig(AppConfig):
    name = 'work_hours'

    def ready(self):
        from . import signals  # noqa: F401
