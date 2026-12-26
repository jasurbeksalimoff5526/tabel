from datetime import date, time
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from accounts.models import User
from departments.services import create_department
from employees.models import Employee, Position

from .models import ShiftType
from .services import (
    ShiftTypeValidationError,
    compute_gross_hours,
    create_shift_type,
    get_effective_break_and_planned_hours,
)


class ShiftTypeServiceTests(APITestCase):
    def test_gross_hours_day_and_night(self):
        self.assertEqual(
            compute_gross_hours(time(8, 0), time(20, 0), False),
            Decimal("12.00"),
        )
        self.assertEqual(
            compute_gross_hours(time(20, 0), time(8, 0), True),
            Decimal("12.00"),
        )
        self.assertEqual(
            compute_gross_hours(time(8, 0), time(17, 0), False),
            Decimal("9.00"),
        )

    def test_crosses_midnight_must_match_times(self):
        with self.assertRaises(ShiftTypeValidationError) as ctx:
            create_shift_type(
                name="Bad Night",
                kind=ShiftType.Kind.NIGHT,
                start_time=time(20, 0),
                end_time=time(8, 0),
                crosses_midnight=False,
                planned_hours=Decimal("11.00"),
            )
        self.assertEqual(ctx.exception.field, "crosses_midnight")

        with self.assertRaises(ShiftTypeValidationError) as ctx:
            create_shift_type(
                name="Bad Day",
                kind=ShiftType.Kind.DAY,
                start_time=time(8, 0),
                end_time=time(20, 0),
                crosses_midnight=True,
                planned_hours=Decimal("11.50"),
            )
        self.assertEqual(ctx.exception.field, "crosses_midnight")

    def test_hours_cannot_exceed_gross_duration(self):
        with self.assertRaises(ShiftTypeValidationError) as ctx:
            create_shift_type(
                name="Too Much Break",
                kind=ShiftType.Kind.DAY,
                start_time=time(8, 0),
                end_time=time(17, 0),
                planned_hours=Decimal("8.00"),
                default_break_hours=Decimal("9.50"),
            )
        self.assertEqual(ctx.exception.field, "default_break_hours")

        with self.assertRaises(ShiftTypeValidationError) as ctx:
            create_shift_type(
                name="Too Many Planned",
                kind=ShiftType.Kind.DAY,
                start_time=time(8, 0),
                end_time=time(17, 0),
                planned_hours=Decimal("9.50"),
                default_break_hours=Decimal("0.50"),
            )
        self.assertEqual(ctx.exception.field, "planned_hours")

    def test_equal_start_and_end_requires_crosses_midnight(self):
        with self.assertRaises(ShiftTypeValidationError) as ctx:
            create_shift_type(
                name="Equal",
                kind=ShiftType.Kind.DAY,
                start_time=time(8, 0),
                end_time=time(8, 0),
                crosses_midnight=False,
                planned_hours=Decimal("10.00"),
            )
        self.assertEqual(ctx.exception.field, "crosses_midnight")

    def test_db_check_constraint_rejects_negative_hours(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                ShiftType.objects.create(
                    name="Negative",
                    kind=ShiftType.Kind.DAY,
                    start_time=time(8, 0),
                    end_time=time(20, 0),
                    planned_hours=Decimal("-1.00"),
                )


class EffectiveHoursTests(APITestCase):
    def setUp(self):
        self.department = create_department(name="Department A", code="A")
        self.position = Position.objects.create(name="Worker", code="W")
        self.exempt_position = Position.objects.create(
            name="Manager", code="MGR", meal_break_exempt=True
        )
        self.user = User.objects.create_user(email="worker@example.com", password="x")
        self.manager_user = User.objects.create_user(
            email="manager@example.com", password="x"
        )
        self.worker = Employee.objects.create(
            user=self.user,
            employee_no="E-1",
            department=self.department,
            position=self.position,
            hire_date=date(2024, 1, 1),
        )
        self.exempt_worker = Employee.objects.create(
            user=self.manager_user,
            employee_no="E-2",
            department=self.department,
            position=self.exempt_position,
            hire_date=date(2024, 1, 1),
        )
        self.day_shift = create_shift_type(
            name="Day",
            kind=ShiftType.Kind.DAY,
            start_time=time(8, 0),
            end_time=time(20, 0),
            planned_hours=Decimal("11.50"),
            default_break_hours=Decimal("0.50"),
        )
        self.night_shift = create_shift_type(
            name="Night",
            kind=ShiftType.Kind.NIGHT,
            start_time=time(20, 0),
            end_time=time(8, 0),
            crosses_midnight=True,
            planned_hours=Decimal("11.00"),
            default_break_hours=Decimal("1.00"),
        )

    def test_day_shift_standard_and_exempt(self):
        self.assertEqual(
            get_effective_break_and_planned_hours(self.day_shift, self.worker),
            (Decimal("0.50"), Decimal("11.50")),
        )
        self.assertEqual(
            get_effective_break_and_planned_hours(
                self.day_shift, self.exempt_worker
            ),
            (Decimal("0.00"), Decimal("12.00")),
        )

    def test_night_shift_standard_and_exempt(self):
        self.assertEqual(
            get_effective_break_and_planned_hours(self.night_shift, self.worker),
            (Decimal("1.00"), Decimal("11.00")),
        )
        self.assertEqual(
            get_effective_break_and_planned_hours(
                self.night_shift, self.exempt_worker
            ),
            (Decimal("0.00"), Decimal("12.00")),
        )


class ShiftTypeAPITests(APITestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            email="admin@example.com", password="x", role=User.Role.ADMIN
        )
        self.employee = User.objects.create_user(
            email="employee@example.com", password="x", role=User.Role.EMPLOYEE
        )
        self.day_shift = create_shift_type(
            name="Day",
            code="D",
            kind=ShiftType.Kind.DAY,
            start_time=time(8, 0),
            end_time=time(20, 0),
            planned_hours=Decimal("11.50"),
            default_break_hours=Decimal("0.50"),
        )
        self.night_shift = create_shift_type(
            name="Night",
            code="N",
            kind=ShiftType.Kind.NIGHT,
            start_time=time(20, 0),
            end_time=time(8, 0),
            crosses_midnight=True,
            planned_hours=Decimal("11.00"),
            default_break_hours=Decimal("1.00"),
            is_active=False,
        )

    def test_requires_authentication(self):
        response = self.client.get(reverse("shift-type-list"))
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_employee_can_read_but_not_write(self):
        self.client.force_authenticate(user=self.employee)
        response = self.client.get(reverse("shift-type-list"))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["count"], 2)

        response = self.client.post(
            reverse("shift-type-list"),
            {
                "name": "Office",
                "kind": "DAY",
                "start_time": "08:00",
                "end_time": "17:00",
                "planned_hours": "8.00",
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_admin_can_create_shift_type(self):
        self.client.force_authenticate(user=self.admin)
        response = self.client.post(
            reverse("shift-type-list"),
            {
                "name": "Office",
                "code": "",
                "kind": "DAY",
                "start_time": "08:00",
                "end_time": "17:00",
                "planned_hours": "8.00",
                "default_break_hours": "0.50",
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        shift_type = ShiftType.objects.get(name="Office")
        self.assertIsNone(shift_type.code)
        self.assertFalse(shift_type.crosses_midnight)

    def test_api_rejects_inconsistent_crosses_midnight(self):
        self.client.force_authenticate(user=self.admin)
        response = self.client.post(
            reverse("shift-type-list"),
            {
                "name": "Bad",
                "kind": "NIGHT",
                "start_time": "20:00",
                "end_time": "08:00",
                "planned_hours": "11.00",
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("crosses_midnight", response.data)

    def test_filter_by_kind_and_is_active(self):
        self.client.force_authenticate(user=self.employee)
        response = self.client.get(reverse("shift-type-list"), {"kind": "NIGHT"})
        names = {row["name"] for row in response.data["results"]}
        self.assertEqual(names, {"Night"})

        response = self.client.get(
            reverse("shift-type-list"), {"is_active": "false"}
        )
        names = {row["name"] for row in response.data["results"]}
        self.assertEqual(names, {"Night"})
