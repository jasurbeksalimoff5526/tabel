from rest_framework.permissions import BasePermission

from .models import User


def _is_admin(user):
    return bool(
        user
        and user.is_authenticated
        and (user.is_superuser or getattr(user, "role", None) == User.Role.ADMIN)
    )


def _is_manager_or_admin(user):
    return bool(
        user
        and user.is_authenticated
        and (
            user.is_superuser
            or getattr(user, "role", None) in (User.Role.ADMIN, User.Role.MANAGER)
        )
    )


class IsAdminRole(BasePermission):
    message = "Admin role is required."

    def has_permission(self, request, view):
        return _is_admin(request.user)


class IsManagerOrAdmin(BasePermission):
    message = "Manager or admin role is required."

    def has_permission(self, request, view):
        return _is_manager_or_admin(request.user)


class IsSelfOrManagerOrAdmin(BasePermission):
    message = "You do not have permission to access this object."

    def has_permission(self, request, view):
        return bool(request.user and request.user.is_authenticated)

    def has_object_permission(self, request, view, obj):
        user = request.user
        if _is_manager_or_admin(user):
            return True
        owner = obj if isinstance(obj, User) else getattr(obj, "user", None)
        if owner is None:
            owner = getattr(obj, "owner", None)
        return bool(owner is not None and getattr(owner, "pk", owner) == user.pk)
