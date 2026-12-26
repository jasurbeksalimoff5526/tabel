from .models import ShiftType


def get_shift_type_queryset():
    return ShiftType.objects.all()


def get_shift_type_by_id(shift_type_id):
    return get_shift_type_queryset().get(pk=shift_type_id)
