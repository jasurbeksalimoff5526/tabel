from django.db import transaction

from .models import Department


class DepartmentHierarchyError(ValueError):
    pass


def validate_department_parent(department_id, parent):
    if parent is None:
        return
    if department_id is not None and parent.pk == department_id:
        raise DepartmentHierarchyError("A department cannot be its own parent.")
    seen = set()
    node = parent
    while node is not None:
        if department_id is not None and node.pk == department_id:
            raise DepartmentHierarchyError("Department hierarchy cannot be circular.")
        if node.pk in seen:
            raise DepartmentHierarchyError("Department hierarchy cannot be circular.")
        seen.add(node.pk)
        node = node.parent


@transaction.atomic
def create_department(*, name, code, parent=None, is_active=True):
    validate_department_parent(None, parent)
    return Department.objects.create(
        name=name,
        code=code,
        parent=parent,
        is_active=is_active,
    )


@transaction.atomic
def update_department(department, **fields):
    if "parent" in fields:
        validate_department_parent(department.pk, fields["parent"])
    for field, value in fields.items():
        setattr(department, field, value)
    department.save()
    return department
