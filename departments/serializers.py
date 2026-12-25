from rest_framework import serializers

from .models import Department
from .services import DepartmentHierarchyError, validate_department_parent


class DepartmentSerializer(serializers.ModelSerializer):
    class Meta:
        model = Department
        fields = ("id", "name", "code", "parent", "is_active", "created_at")
        read_only_fields = ("id", "created_at")

    def validate_parent(self, parent):
        instance = self.instance
        try:
            validate_department_parent(instance.pk if instance else None, parent)
        except DepartmentHierarchyError as exc:
            raise serializers.ValidationError(str(exc))
        return parent
