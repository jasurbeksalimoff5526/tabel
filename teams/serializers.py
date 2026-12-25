from rest_framework import serializers

from .models import Team


class TeamSerializer(serializers.ModelSerializer):
    class Meta:
        model = Team
        fields = ("id", "name", "department", "lead", "is_active", "created_at")
        read_only_fields = ("id", "created_at")

    def validate(self, attrs):
        instance = self.instance
        department = attrs.get(
            "department", instance.department if instance else None
        )
        lead = attrs.get("lead", instance.lead if instance else None)
        if (
            department is not None
            and lead is not None
            and lead.department_id != department.pk
        ):
            raise serializers.ValidationError(
                {"lead": "Team lead must belong to the team's department."}
            )

        name = attrs.get("name", instance.name if instance else None)
        if department is not None and name:
            duplicates = Team.objects.filter(department=department, name=name)
            if instance is not None:
                duplicates = duplicates.exclude(pk=instance.pk)
            if duplicates.exists():
                raise serializers.ValidationError(
                    {
                        "name": (
                            "A team with this name already exists in the department."
                        )
                    }
                )
        return attrs
