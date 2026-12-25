from .models import Department


def get_department_queryset():
    return Department.objects.select_related("parent")


def get_department_by_id(department_id):
    return get_department_queryset().get(pk=department_id)
