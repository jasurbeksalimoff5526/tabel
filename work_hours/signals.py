from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver

from .cache import invalidate_summary_cache
from .models import EmployeeWorkHours, NormAdjustment, NormAdjustmentLine


@receiver(post_save, sender=EmployeeWorkHours)
@receiver(post_delete, sender=EmployeeWorkHours)
@receiver(post_save, sender=NormAdjustment)
@receiver(post_delete, sender=NormAdjustment)
@receiver(post_save, sender=NormAdjustmentLine)
@receiver(post_delete, sender=NormAdjustmentLine)
def invalidate_work_hours_summary(sender, **kwargs):
    invalidate_summary_cache()
