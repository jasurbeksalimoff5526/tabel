from .models import Team


def get_team_queryset():
    return Team.objects.select_related("department", "lead", "lead__user")


def get_team_by_id(team_id):
    return get_team_queryset().get(pk=team_id)
