from django_filters.rest_framework import DjangoFilterBackend
from rest_framework.permissions import IsAuthenticated
from rest_framework.viewsets import ModelViewSet

from accounts.permissions import IsAdminRole

from .selectors import get_shift_type_queryset
from .serializers import ShiftTypeSerializer


class ShiftTypeViewSet(ModelViewSet):
    serializer_class = ShiftTypeSerializer
    filter_backends = [DjangoFilterBackend]
    filterset_fields = ["kind", "is_active"]

    def get_permissions(self):
        if self.action in ("list", "retrieve"):
            return [IsAuthenticated()]
        return [IsAdminRole()]

    def get_queryset(self):
        return get_shift_type_queryset()
