from datetime import date

from django.db import IntegrityError, transaction
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from accounts.models import User
from departments.services import create_department
from teams.services import create_team

from .models import Employee, Position
from .services import EmployeeValidationError, create_employee, update_employee


class EmployeeModelTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            email="worker@example.com", password="x"
        )
        self.other_user = User.objects.create_user(
            email="other@example.com", password="x"
        )
        self.department = create_department(name="Department A", code="A")
        self.other_department = create_department(name="Department B", code="B")
        self.team = create_team(name="Team A", department=self.department)
        self.position = Position.objects.create(name="Operator", code="OP")
        self.exempt_position = Position.objects.create(
            name="Manager", code="MGR", meal_break_exempt=True
        )

    def test_position_defaults_and_exempt_flag(self):
        self.assertFalse(self.position.meal_break_exempt)
        self.assertTrue(self.exempt_position.meal_break_exempt)

    def test_work_regime_choices_and_default(self):
        self.assertEqual(Employee.WorkRegime.FIVE_DAY, "15")
        self.assertEqual(Employee.WorkRegime.SHIFT, "17")
        employee = Employee.objects.create(
            user=self.user,
            employee_no="E-1",
            department=self.department,
            position=self.other_position(),
            hire_date=date(2024, 1, 1),
        )
        self.assertEqual(employee.work_regime, "17")

    def other_position(self):
        return Position.objects.create(name="Helper", code="HLP")

    def test_employee_team_must_match_department(self):
        with self.assertRaises(EmployeeValidationError):
            create_employee(
                user=self.user,
                employee_no="E-2",
                department=self.other_department,
                team=self.team,
                position=self.position,
                hire_date=date(2024, 1, 1),
            )

    def test_update_employee_rejects_cross_department_team(self):
        employee = create_employee(
            user=self.user,
            employee_no="E-3",
            department=self.department,
            team=self.team,
            position=self.position,
            hire_date=date(2024, 1, 1),
        )
        with self.assertRaises(EmployeeValidationError):
            update_employee(employee, department=self.other_department)

    def test_termination_date_before_hire_date_violates_db_constraint(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Employee.objects.create(
                    user=self.user,
                    employee_no="E-4",
                    department=self.department,
                    position=self.position,
                    hire_date=date(2024, 5, 1),
                    termination_date=date(2024, 4, 30),
                )

    def test_termination_date_equal_hire_date_allowed(self):
        employee = create_employee(
            user=self.user,
            employee_no="E-5",
            department=self.department,
            position=self.position,
            hire_date=date(2024, 5, 1),
            termination_date=date(2024, 5, 1),
        )
        self.assertEqual(employee.termination_date, employee.hire_date)


class PositionAPITests(APITestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            email="admin@example.com", password="x", role=User.Role.ADMIN
        )
        self.employee_user = User.objects.create_user(
            email="employee@example.com", password="x", role=User.Role.EMPLOYEE
        )
        Position.objects.create(name="Operator", code="OP")
        Position.objects.create(name="Manager", code="MGR", meal_break_exempt=True)

    def test_requires_authentication(self):
        response = self.client.get(reverse("position-list"))
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_employee_can_read_but_not_write(self):
        self.client.force_authenticate(user=self.employee_user)
        response = self.client.get(reverse("position-list"))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["count"], 2)

        response = self.client.post(
            reverse("position-list"),
            {"name": "Driver", "code": "DRV"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_admin_can_create_position_with_exempt_flag(self):
        self.client.force_authenticate(user=self.admin)
        response = self.client.post(
            reverse("position-list"),
            {"name": "Director", "code": "DIR", "meal_break_exempt": True},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertTrue(Position.objects.get(code="DIR").meal_break_exempt)

    def test_filter_by_meal_break_exempt_and_is_active(self):
        Position.objects.create(name="Inactive", code="INACT", is_active=False)
        self.client.force_authenticate(user=self.employee_user)

        response = self.client.get(
            reverse("position-list"), {"meal_break_exempt": "true"}
        )
        names = {row["name"] for row in response.data["results"]}
        self.assertEqual(names, {"Manager"})

        response = self.client.get(reverse("position-list"), {"is_active": "false"})
        names = {row["name"] for row in response.data["results"]}
        self.assertEqual(names, {"Inactive"})


class EmployeeAPITests(APITestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            email="admin@example.com", password="x", role=User.Role.ADMIN
        )
        self.manager = User.objects.create_user(
            email="manager@example.com", password="x", role=User.Role.MANAGER
        )
        self.employee_user = User.objects.create_user(
            email="employee@example.com", password="x", role=User.Role.EMPLOYEE
        )
        self.other_user = User.objects.create_user(
            email="other@example.com", password="x", role=User.Role.EMPLOYEE
        )
        self.department = create_department(name="Department A", code="A")
        self.other_department = create_department(name="Department B", code="B")
        self.team = create_team(name="Team A", department=self.department)
        self.position = Position.objects.create(name="Operator", code="OP")
        self.employee = create_employee(
            user=self.employee_user,
            employee_no="E-1",
            department=self.department,
            team=self.team,
            position=self.position,
            hire_date=date(2024, 1, 1),
            work_regime=Employee.WorkRegime.FIVE_DAY,
        )
        self.other_employee = create_employee(
            user=self.other_user,
            employee_no="E-2",
            department=self.other_department,
            position=self.position,
            hire_date=date(2024, 1, 1),
        )

    def test_requires_authentication(self):
        response = self.client.get(reverse("employee-list"))
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_employee_sees_only_own_record(self):
        self.client.force_authenticate(user=self.employee_user)
        response = self.client.get(reverse("employee-list"))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["count"], 1)
        self.assertEqual(response.data["results"][0]["employee_no"], "E-1")

        response = self.client.get(
            reverse("employee-detail", args=[self.other_employee.pk])
        )
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_manager_sees_all_records(self):
        self.client.force_authenticate(user=self.manager)
        response = self.client.get(reverse("employee-list"))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["count"], 2)

    def test_admin_sees_all_records(self):
        self.client.force_authenticate(user=self.admin)
        response = self.client.get(reverse("employee-list"))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["count"], 2)

    def test_employee_cannot_write(self):
        self.client.force_authenticate(user=self.employee_user)
        response = self.client.patch(
            reverse("employee-detail", args=[self.employee.pk]),
            {"work_regime": "17"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_manager_can_create_employee(self):
        new_user = User.objects.create_user(
            email="new@example.com", password="x"
        )
        self.client.force_authenticate(user=self.manager)
        response = self.client.post(
            reverse("employee-list"),
            {
                "user": new_user.pk,
                "employee_no": "E-3",
                "department": self.department.pk,
                "team": self.team.pk,
                "position": self.position.pk,
                "work_regime": "15",
                "hire_date": "2024-02-01",
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["work_regime"], "15")

    def test_api_rejects_team_from_other_department(self):
        self.client.force_authenticate(user=self.admin)
        response = self.client.patch(
            reverse("employee-detail", args=[self.other_employee.pk]),
            {"team": self.team.pk},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("team", response.data)

    def test_api_rejects_termination_before_hire(self):
        self.client.force_authenticate(user=self.admin)
        response = self.client.patch(
            reverse("employee-detail", args=[self.employee.pk]),
            {"termination_date": "2023-12-31"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("termination_date", response.data)

    def test_filter_by_department_team_position_work_regime_is_active(self):
        self.client.force_authenticate(user=self.admin)

        response = self.client.get(
            reverse("employee-list"), {"department": self.department.pk}
        )
        self.assertEqual(response.data["count"], 1)

        response = self.client.get(reverse("employee-list"), {"team": self.team.pk})
        self.assertEqual(response.data["count"], 1)

        response = self.client.get(
            reverse("employee-list"), {"position": self.position.pk}
        )
        self.assertEqual(response.data["count"], 2)

        response = self.client.get(
            reverse("employee-list"), {"work_regime": "15"}
        )
        self.assertEqual(response.data["count"], 1)

        response = self.client.get(reverse("employee-list"), {"is_active": "false"})
        self.assertEqual(response.data["count"], 0)
