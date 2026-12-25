from types import SimpleNamespace

from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from .models import User
from .permissions import IsAdminRole, IsManagerOrAdmin, IsSelfOrManagerOrAdmin


class UserManagerTests(APITestCase):
    def test_create_user_normalizes_email_and_defaults_to_employee(self):
        user = User.objects.create_user(
            email="  John.Doe@Example.COM ", password="secret123"
        )
        self.assertEqual(user.email, "John.Doe@example.com")
        self.assertEqual(user.role, User.Role.EMPLOYEE)
        self.assertTrue(user.check_password("secret123"))
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)

    def test_create_user_requires_email(self):
        with self.assertRaises(ValueError):
            User.objects.create_user(email="", password="secret123")

    def test_create_superuser_sets_admin_role(self):
        admin = User.objects.create_superuser(
            email="Admin@Example.com", password="secret123"
        )
        self.assertEqual(admin.email, "Admin@example.com")
        self.assertEqual(admin.role, User.Role.ADMIN)
        self.assertTrue(admin.is_staff)
        self.assertTrue(admin.is_superuser)


class AuthAPITests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            email="employee@example.com",
            password="secret123",
            first_name="John",
            last_name="Doe",
        )

    def test_login_returns_tokens_role_and_user(self):
        response = self.client.post(
            reverse("accounts:token_obtain_pair"),
            {"email": "employee@example.com", "password": "secret123"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("access", response.data)
        self.assertIn("refresh", response.data)
        self.assertEqual(response.data["role"], User.Role.EMPLOYEE)
        self.assertEqual(response.data["user"]["email"], "employee@example.com")

    def test_login_rejects_invalid_password(self):
        response = self.client.post(
            reverse("accounts:token_obtain_pair"),
            {"email": "employee@example.com", "password": "wrong"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_refresh_returns_new_access_token(self):
        login = self.client.post(
            reverse("accounts:token_obtain_pair"),
            {"email": "employee@example.com", "password": "secret123"},
            format="json",
        )
        response = self.client.post(
            reverse("accounts:token_refresh"),
            {"refresh": login.data["refresh"]},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("access", response.data)

    def test_me_requires_authentication(self):
        response = self.client.get(reverse("accounts:me"))
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_me_returns_current_user_profile(self):
        login = self.client.post(
            reverse("accounts:token_obtain_pair"),
            {"email": "employee@example.com", "password": "secret123"},
            format="json",
        )
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {login.data['access']}")
        response = self.client.get(reverse("accounts:me"))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            response.data,
            {
                "id": self.user.id,
                "email": "employee@example.com",
                "first_name": "John",
                "last_name": "Doe",
                "role": User.Role.EMPLOYEE,
                "is_active": True,
            },
        )


class PermissionTests(APITestCase):
    def _request(self, user):
        return SimpleNamespace(user=user)

    def test_is_admin_role(self):
        admin = User.objects.create_user(
            email="admin@example.com", password="x", role=User.Role.ADMIN
        )
        manager = User.objects.create_user(
            email="manager@example.com", password="x", role=User.Role.MANAGER
        )
        superuser = User.objects.create_superuser(email="super@example.com", password="x")
        self.assertTrue(IsAdminRole().has_permission(self._request(admin), None))
        self.assertTrue(IsAdminRole().has_permission(self._request(superuser), None))
        self.assertFalse(IsAdminRole().has_permission(self._request(manager), None))

    def test_is_manager_or_admin(self):
        manager = User.objects.create_user(
            email="manager@example.com", password="x", role=User.Role.MANAGER
        )
        employee = User.objects.create_user(email="employee@example.com", password="x")
        superuser = User.objects.create_superuser(email="super@example.com", password="x")
        self.assertTrue(IsManagerOrAdmin().has_permission(self._request(manager), None))
        self.assertTrue(IsManagerOrAdmin().has_permission(self._request(superuser), None))
        self.assertFalse(IsManagerOrAdmin().has_permission(self._request(employee), None))

    def test_is_self_or_manager_or_admin(self):
        employee = User.objects.create_user(email="employee@example.com", password="x")
        other = User.objects.create_user(email="other@example.com", password="x")
        manager = User.objects.create_user(
            email="manager@example.com", password="x", role=User.Role.MANAGER
        )
        permission = IsSelfOrManagerOrAdmin()
        self.assertTrue(
            permission.has_object_permission(self._request(employee), None, employee)
        )
        self.assertFalse(
            permission.has_object_permission(self._request(employee), None, other)
        )
        self.assertTrue(
            permission.has_object_permission(self._request(manager), None, other)
        )
        anonymous = SimpleNamespace(user=SimpleNamespace(is_authenticated=False))
        self.assertFalse(permission.has_permission(anonymous, None))
