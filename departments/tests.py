from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from accounts.models import User

from .models import Department
from .services import (
    DepartmentHierarchyError,
    create_department,
    update_department,
)


class DepartmentHierarchyTests(APITestCase):
    def setUp(self):
        self.head = create_department(name="Head Office", code="HQ")
        self.child = create_department(name="IT", code="IT", parent=self.head)

    def test_department_cannot_be_own_parent(self):
        with self.assertRaises(DepartmentHierarchyError):
            update_department(self.child, parent=self.child)

    def test_department_cannot_create_circular_hierarchy(self):
        with self.assertRaises(DepartmentHierarchyError):
            update_department(self.head, parent=self.child)

    def test_department_can_change_parent_within_tree_without_cycle(self):
        branch = create_department(name="Branch", code="BR")
        updated = update_department(self.child, parent=branch)
        self.assertEqual(updated.parent, branch)

    def test_code_is_unique(self):
        from django.db import IntegrityError, transaction

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Department.objects.create(name="Duplicate", code="HQ")


class DepartmentAPITests(APITestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            email="admin@example.com", password="x", role=User.Role.ADMIN
        )
        self.employee = User.objects.create_user(
            email="employee@example.com", password="x", role=User.Role.EMPLOYEE
        )
        self.head = create_department(name="Head Office", code="HQ")
        self.child = create_department(name="IT", code="IT", parent=self.head)

    def test_requires_authentication(self):
        response = self.client.get(reverse("department-list"))
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_employee_can_read_but_not_write(self):
        self.client.force_authenticate(user=self.employee)
        response = self.client.get(reverse("department-list"))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["count"], 2)

        response = self.client.post(
            reverse("department-list"),
            {"name": "Finance", "code": "FIN"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_admin_can_create_department(self):
        self.client.force_authenticate(user=self.admin)
        response = self.client.post(
            reverse("department-list"),
            {"name": "Finance", "code": "FIN", "parent": self.head.pk},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(Department.objects.get(code="FIN").parent, self.head)

    def test_admin_cannot_set_self_or_cycle_parent(self):
        self.client.force_authenticate(user=self.admin)
        response = self.client.patch(
            reverse("department-detail", args=[self.head.pk]),
            {"parent": self.child.pk},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

        response = self.client.patch(
            reverse("department-detail", args=[self.child.pk]),
            {"parent": self.child.pk},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_filter_by_parent_and_is_active(self):
        inactive = create_department(
            name="Inactive", code="INACT", parent=self.head, is_active=False
        )
        self.client.force_authenticate(user=self.employee)

        response = self.client.get(
            reverse("department-list"), {"parent": self.head.pk}
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        codes = {row["code"] for row in response.data["results"]}
        self.assertEqual(codes, {"IT", "INACT"})

        response = self.client.get(
            reverse("department-list"), {"parent": self.head.pk, "is_active": "false"}
        )
        codes = {row["code"] for row in response.data["results"]}
        self.assertEqual(codes, {"INACT"})
        self.assertEqual(inactive.is_active, False)
