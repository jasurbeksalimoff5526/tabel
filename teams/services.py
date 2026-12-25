from django.db import transaction

from .models import Team


class TeamLeadDepartmentError(ValueError):
    pass


def validate_team_lead(*, department, lead):
    if lead is not None and lead.department_id != department.pk:
        raise TeamLeadDepartmentError(
            "Team lead must belong to the team's department."
        )


@transaction.atomic
def create_team(*, name, department, lead=None, is_active=True):
    validate_team_lead(department=department, lead=lead)
    return Team.objects.create(
        name=name,
        department=department,
        lead=lead,
        is_active=is_active,
    )


@transaction.atomic
def update_team(team, **fields):
    department = fields.get("department", team.department)
    lead = fields.get("lead", team.lead)
    validate_team_lead(department=department, lead=lead)
    for field, value in fields.items():
        setattr(team, field, value)
    team.save()
    return team
