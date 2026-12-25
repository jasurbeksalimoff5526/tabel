from django_filters.rest_framework import DjangoFilterBackend
from rest_framework.permissions import IsAuthenticated
from rest_framework.viewsets import ModelViewSet

from accounts.permissions import IsAdminRole, IsManagerOrAdmin

from .selectors import (
    get_employee_queryset,
    get_position_queryset,
    scope_employees_queryset,
)
from .serializers import EmployeeSerializer, PositionSerializer


class PositionViewSet(ModelViewSet):
    serializer_class = PositionSerializer
    filter_backends = [DjangoFilterBackend]
    filterset_fields = ["meal_break_exempt", "is_active"]

    def get_permissions(self):
        if self.action in ("list", "retrieve"):
            return [IsAuthenticated()]
        return [IsAdminRole()]

    def get_queryset(self):
        return get_position_queryset()


class EmployeeViewSet(ModelViewSet):
    serializer_class = EmployeeSerializer
    filter_backends = [DjangoFilterBackend]
    filterset_fields = ["department", "team", "position", "work_regime", "is_active"]

    def get_permissions(self):
        if self.action in ("list", "retrieve"):
            return [IsAuthenticated()]
        return [IsManagerOrAdmin()]

    def get_queryset(self):
        return scope_employees_queryset(
            self.request.user, queryset=get_employee_queryset()
        )
