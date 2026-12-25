from datetime import date

from django.db import IntegrityError, transaction
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from accounts.models import User
from departments.services import create_department
from employees.models import Employee, Position

from .models import Team
from .services import TeamLeadDepartmentError, create_team, update_team


class TeamTests(APITestCase):
    def setUp(self):
        self.dep_a = create_department(name="Department A", code="A")
        self.dep_b = create_department(name="Department B", code="B")
        self.position = Position.objects.create(name="Worker", code="W")
        self.lead_user = User.objects.create_user(
            email="lead@example.com", password="x"
        )
        self.lead = Employee.objects.create(
            user=self.lead_user,
            employee_no="E-1",
            department=self.dep_a,
            position=self.position,
            hire_date=date(2024, 1, 1),
        )

    def test_unique_name_per_department(self):
        create_team(name="Team 1", department=self.dep_a)
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Team.objects.create(name="Team 1", department=self.dep_a)

    def test_same_name_allowed_in_different_departments(self):
        create_team(name="Team 1", department=self.dep_a)
        team = create_team(name="Team 1", department=self.dep_b)
        self.assertEqual(team.department, self.dep_b)

    def test_lead_must_belong_to_team_department(self):
        with self.assertRaises(TeamLeadDepartmentError):
            create_team(name="Team 2", department=self.dep_b, lead=self.lead)

    def test_update_team_validates_lead_department(self):
        team = create_team(name="Team 3", department=self.dep_a, lead=self.lead)
        with self.assertRaises(TeamLeadDepartmentError):
            update_team(team, department=self.dep_b)

    def test_valid_lead_assignable(self):
        team = create_team(name="Team 4", department=self.dep_a, lead=self.lead)
        self.assertEqual(team.lead, self.lead)


class TeamAPITests(APITestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            email="admin@example.com", password="x", role=User.Role.ADMIN
        )
        self.manager = User.objects.create_user(
            email="manager@example.com", password="x", role=User.Role.MANAGER
        )
        self.employee = User.objects.create_user(
            email="employee@example.com", password="x", role=User.Role.EMPLOYEE
        )
        self.dep_a = create_department(name="Department A", code="A")
        self.dep_b = create_department(name="Department B", code="B")
        self.position = Position.objects.create(name="Worker", code="W")
        self.lead = Employee.objects.create(
            user=User.objects.create_user(email="lead@example.com", password="x"),
            employee_no="E-1",
            department=self.dep_a,
            position=self.position,
            hire_date=date(2024, 1, 1),
        )

    def test_employee_can_read_but_not_write(self):
        create_team(name="Team A", department=self.dep_a)
        self.client.force_authenticate(user=self.employee)

        response = self.client.get(reverse("team-list"))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["count"], 1)

        response = self.client.post(
            reverse("team-list"),
            {"name": "Team B", "department": self.dep_a.pk},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_manager_can_create_team(self):
        self.client.force_authenticate(user=self.manager)
        response = self.client.post(
            reverse("team-list"),
            {"name": "Team B", "department": self.dep_a.pk, "lead": self.lead.pk},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["lead"], self.lead.pk)

    def test_api_rejects_lead_from_other_department(self):
        self.client.force_authenticate(user=self.admin)
        response = self.client.post(
            reverse("team-list"),
            {"name": "Team C", "department": self.dep_b.pk, "lead": self.lead.pk},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("lead", response.data)

    def test_api_rejects_duplicate_team_name_in_department(self):
        create_team(name="Team A", department=self.dep_a)
        self.client.force_authenticate(user=self.admin)
        response = self.client.post(
            reverse("team-list"),
            {"name": "Team A", "department": self.dep_a.pk},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_filter_by_department_and_is_active(self):
        create_team(name="Active Team", department=self.dep_a)
        create_team(name="Inactive Team", department=self.dep_a, is_active=False)
        create_team(name="Other Team", department=self.dep_b)
        self.client.force_authenticate(user=self.employee)

        response = self.client.get(
            reverse("team-list"), {"department": self.dep_a.pk, "is_active": "true"}
        )
        names = {row["name"] for row in response.data["results"]}
        self.assertEqual(names, {"Active Team"})
