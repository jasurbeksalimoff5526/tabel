from datetime import date, time
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from accounts.models import User
from departments.services import create_department
from employees.models import Employee, Position
from employees.services import create_employee
from shifts.models import ShiftType
from shifts.services import create_shift_type
from teams.services import create_team

from .models import CalendarDay, ShiftAssignment
from .selectors import get_day_type, is_pre_holiday_date
from .services import (
    ScheduleValidationError,
    bulk_assign_shift_assignments,
    create_calendar_day,
    create_shift_assignment,
    update_shift_assignment,
)


class CalendarDaySelectorTests(APITestCase):
    def test_weekday_fallback(self):
        self.assertEqual(get_day_type(date(2024, 1, 1)), "WORKDAY")
        self.assertEqual(get_day_type(date(2024, 1, 6)), "SATURDAY")
        self.assertEqual(get_day_type(date(2024, 1, 7)), "SUNDAY")

    def test_calendar_day_overrides_weekday_fallback(self):
        create_calendar_day(
            date=date(2024, 1, 1),
            day_type=CalendarDay.DayType.HOLIDAY,
            name="New Year",
        )
        self.assertEqual(get_day_type(date(2024, 1, 1)), "HOLIDAY")

    def test_inactive_calendar_day_is_ignored(self):
        create_calendar_day(
            date=date(2024, 1, 1),
            day_type=CalendarDay.DayType.HOLIDAY,
            is_active=False,
        )
        self.assertEqual(get_day_type(date(2024, 1, 1)), "WORKDAY")

    def test_pre_holiday_before_holiday_across_month_end(self):
        create_calendar_day(
            date=date(2025, 2, 1),
            day_type=CalendarDay.DayType.HOLIDAY,
            name="Holiday",
        )
        self.assertTrue(is_pre_holiday_date(date(2025, 1, 31)))
        self.assertFalse(is_pre_holiday_date(date(2025, 1, 30)))

    def test_explicit_pre_holiday_override(self):
        create_calendar_day(
            date=date(2024, 6, 10),
            day_type=CalendarDay.DayType.WORKDAY,
            is_pre_holiday=True,
        )
        self.assertTrue(is_pre_holiday_date(date(2024, 6, 10)))

    def test_inactive_pre_holiday_override_is_ignored(self):
        create_calendar_day(
            date=date(2024, 6, 10),
            day_type=CalendarDay.DayType.WORKDAY,
            is_pre_holiday=True,
            is_active=False,
        )
        self.assertFalse(is_pre_holiday_date(date(2024, 6, 10)))


class CalendarDayAPITests(APITestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            email="admin@example.com", password="x", role=User.Role.ADMIN
        )
        self.employee = User.objects.create_user(
            email="employee@example.com", password="x", role=User.Role.EMPLOYEE
        )
        create_calendar_day(
            date=date(2025, 1, 1),
            day_type=CalendarDay.DayType.HOLIDAY,
            name="New Year",
        )
        create_calendar_day(
            date=date(2025, 1, 2),
            day_type=CalendarDay.DayType.WORKDAY,
            is_active=False,
        )

    def test_requires_authentication(self):
        response = self.client.get(reverse("calendar-day-list"))
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_employee_can_read_but_not_write(self):
        self.client.force_authenticate(user=self.employee)
        response = self.client.get(reverse("calendar-day-list"))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["count"], 2)

        response = self.client.post(
            reverse("calendar-day-list"),
            {"date": "2025-03-08", "day_type": "HOLIDAY"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_admin_can_create_calendar_day(self):
        self.client.force_authenticate(user=self.admin)
        response = self.client.post(
            reverse("calendar-day-list"),
            {
                "date": "2025-03-08",
                "day_type": "HOLIDAY",
                "name": "Women's Day",
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertTrue(CalendarDay.objects.filter(date=date(2025, 3, 8)).exists())

    def test_filter_by_day_type_is_active_and_date_range(self):
        self.client.force_authenticate(user=self.employee)
        response = self.client.get(
            reverse("calendar-day-list"), {"day_type": "HOLIDAY"}
        )
        self.assertEqual(response.data["count"], 1)

        response = self.client.get(
            reverse("calendar-day-list"),
            {"is_active": "false"},
        )
        self.assertEqual(response.data["count"], 1)

        response = self.client.get(
            reverse("calendar-day-list"),
            {"date_from": "2025-01-02", "date_to": "2025-01-31"},
        )
        self.assertEqual(response.data["count"], 1)
        self.assertEqual(response.data["results"][0]["date"], "2025-01-02")


class ScheduleTestMixin:
    def create_base_data(self):
        self.department = create_department(name="Department A", code="A")
        self.other_department = create_department(name="Department B", code="B")
        self.team = create_team(name="Team A", department=self.department)
        self.position = Position.objects.create(name="Worker", code="W")
        self.exempt_position = Position.objects.create(
            name="Manager", code="MGR", meal_break_exempt=True
        )
        self.employee_user = User.objects.create_user(
            email="employee@example.com", password="x"
        )
        self.other_user = User.objects.create_user(
            email="other@example.com", password="x"
        )
        self.employee = create_employee(
            user=self.employee_user,
            employee_no="E-1",
            department=self.department,
            team=self.team,
            position=self.position,
            hire_date=date(2024, 1, 1),
            termination_date=date(2024, 12, 31),
        )
        self.exempt_employee = create_employee(
            user=self.other_user,
            employee_no="E-2",
            department=self.other_department,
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


class ShiftAssignmentServiceTests(ScheduleTestMixin, APITestCase):
    def setUp(self):
        self.create_base_data()

    def test_planned_hours_auto_computed_on_create(self):
        standard = create_shift_assignment(
            employee=self.employee,
            shift_type=self.day_shift,
            work_date=date(2024, 3, 1),
        )
        exempt = create_shift_assignment(
            employee=self.exempt_employee,
            shift_type=self.day_shift,
            work_date=date(2024, 3, 1),
        )
        self.assertEqual(standard.planned_hours, Decimal("11.50"))
        self.assertEqual(exempt.planned_hours, Decimal("12.00"))

        night = create_shift_assignment(
            employee=self.employee,
            shift_type=self.night_shift,
            work_date=date(2024, 3, 2),
        )
        self.assertEqual(night.planned_hours, Decimal("11.00"))

    def test_work_date_must_be_within_employment_window(self):
        with self.assertRaises(ScheduleValidationError):
            create_shift_assignment(
                employee=self.employee,
                shift_type=self.day_shift,
                work_date=date(2023, 12, 31),
            )
        with self.assertRaises(ScheduleValidationError):
            create_shift_assignment(
                employee=self.employee,
                shift_type=self.day_shift,
                work_date=date(2025, 1, 1),
            )
        boundary = create_shift_assignment(
            employee=self.employee,
            shift_type=self.day_shift,
            work_date=date(2024, 12, 31),
        )
        self.assertEqual(boundary.work_date, date(2024, 12, 31))

    def test_partial_unique_constraint_allows_cancelled_replacement(self):
        assignment = create_shift_assignment(
            employee=self.employee,
            shift_type=self.day_shift,
            work_date=date(2024, 3, 1),
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                ShiftAssignment.objects.create(
                    employee=self.employee,
                    shift_type=self.night_shift,
                    work_date=date(2024, 3, 1),
                    planned_hours=Decimal("11.00"),
                )

        update_shift_assignment(
            assignment, status=ShiftAssignment.Status.CANCELLED
        )
        replacement = create_shift_assignment(
            employee=self.employee,
            shift_type=self.night_shift,
            work_date=date(2024, 3, 1),
        )
        self.assertEqual(replacement.status, ShiftAssignment.Status.PLANNED)
        self.assertEqual(
            ShiftAssignment.objects.filter(
                employee=self.employee, work_date=date(2024, 3, 1)
            ).count(),
            2,
        )

    def test_bulk_assign_creates_then_upserts(self):
        assignments, created, updated = bulk_assign_shift_assignments(
            items=[
                {
                    "employee": self.employee,
                    "shift_type": self.day_shift,
                    "work_date": date(2024, 4, 1),
                },
                {
                    "employee": self.exempt_employee,
                    "shift_type": self.night_shift,
                    "work_date": date(2024, 4, 1),
                },
            ]
        )
        self.assertEqual((created, updated), (2, 0))
        self.assertEqual(assignments[1].planned_hours, Decimal("12.00"))

        assignments, created, updated = bulk_assign_shift_assignments(
            items=[
                {
                    "employee": self.employee,
                    "shift_type": self.night_shift,
                    "work_date": date(2024, 4, 1),
                    "status": ShiftAssignment.Status.CONFIRMED,
                },
            ]
        )
        self.assertEqual((created, updated), (0, 1))
        self.assertEqual(
            ShiftAssignment.objects.filter(
                employee=self.employee, work_date=date(2024, 4, 1)
            ).count(),
            1,
        )
        refreshed = ShiftAssignment.objects.get(pk=assignments[0].pk)
        self.assertEqual(refreshed.shift_type, self.night_shift)
        self.assertEqual(refreshed.status, ShiftAssignment.Status.CONFIRMED)
        self.assertEqual(refreshed.planned_hours, Decimal("11.00"))

    def test_bulk_assign_is_atomic_on_validation_error(self):
        with self.assertRaises(ScheduleValidationError):
            bulk_assign_shift_assignments(
                items=[
                    {
                        "employee": self.employee,
                        "shift_type": self.day_shift,
                        "work_date": date(2024, 4, 1),
                    },
                    {
                        "employee": self.employee,
                        "shift_type": self.day_shift,
                        "work_date": date(2023, 1, 1),
                    },
                ]
            )
        self.assertEqual(ShiftAssignment.objects.count(), 0)


class ShiftAssignmentAPITests(ScheduleTestMixin, APITestCase):
    def setUp(self):
        self.create_base_data()
        self.admin = User.objects.create_user(
            email="admin@example.com", password="x", role=User.Role.ADMIN
        )
        self.manager = User.objects.create_user(
            email="manager@example.com", password="x", role=User.Role.MANAGER
        )
        self.own_assignment = create_shift_assignment(
            employee=self.employee,
            shift_type=self.day_shift,
            work_date=date(2024, 3, 1),
        )
        self.other_assignment = create_shift_assignment(
            employee=self.exempt_employee,
            shift_type=self.night_shift,
            work_date=date(2024, 3, 1),
        )

    def test_requires_authentication(self):
        response = self.client.get(reverse("schedule-list"))
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_employee_sees_only_own_assignments(self):
        self.client.force_authenticate(user=self.employee_user)
        response = self.client.get(reverse("schedule-list"))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["count"], 1)
        self.assertEqual(response.data["results"][0]["employee"], self.employee.pk)

        response = self.client.get(
            reverse("schedule-detail", args=[self.other_assignment.pk])
        )
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_manager_sees_all_assignments_and_can_create(self):
        self.client.force_authenticate(user=self.manager)
        response = self.client.get(reverse("schedule-list"))
        self.assertEqual(response.data["count"], 2)

        response = self.client.post(
            reverse("schedule-list"),
            {
                "employee": self.employee.pk,
                "shift_type": self.night_shift.pk,
                "work_date": "2024-03-02",
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["planned_hours"], "11.00")

    def test_employee_cannot_write_or_bulk_assign(self):
        self.client.force_authenticate(user=self.employee_user)
        response = self.client.post(
            reverse("schedule-list"),
            {
                "employee": self.employee.pk,
                "shift_type": self.day_shift.pk,
                "work_date": "2024-03-02",
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

        response = self.client.post(
            reverse("schedule-bulk-assign"),
            {
                "assignments": [
                    {
                        "employee": self.employee.pk,
                        "shift_type": self.day_shift.pk,
                        "work_date": "2024-03-02",
                    }
                ]
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

        response = self.client.patch(
            reverse("schedule-detail", args=[self.own_assignment.pk]),
            {"status": "CONFIRMED"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_manager_bulk_assign_and_upsert(self):
        self.client.force_authenticate(user=self.manager)
        payload = {
            "assignments": [
                {
                    "employee": self.employee.pk,
                    "shift_type": self.day_shift.pk,
                    "work_date": "2024-03-05",
                },
                {
                    "employee": self.exempt_employee.pk,
                    "shift_type": self.day_shift.pk,
                    "work_date": "2024-03-05",
                },
            ]
        }
        response = self.client.post(
            reverse("schedule-bulk-assign"), payload, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["created"], 2)
        self.assertEqual(response.data["updated"], 0)
        self.assertEqual(response.data["assignments"][1]["planned_hours"], "12.00")

        response = self.client.post(
            reverse("schedule-bulk-assign"),
            {
                "assignments": [
                    {
                        "employee": self.employee.pk,
                        "shift_type": self.night_shift.pk,
                        "work_date": "2024-03-05",
                        "status": "CONFIRMED",
                    }
                ]
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["created"], 0)
        self.assertEqual(response.data["updated"], 1)
        self.assertEqual(response.data["assignments"][0]["status"], "CONFIRMED")
        self.assertEqual(
            ShiftAssignment.objects.filter(
                employee=self.employee, work_date=date(2024, 3, 5)
            ).count(),
            1,
        )

    def test_api_rejects_work_date_outside_employment_window(self):
        self.client.force_authenticate(user=self.admin)
        response = self.client.post(
            reverse("schedule-list"),
            {
                "employee": self.employee.pk,
                "shift_type": self.day_shift.pk,
                "work_date": "2025-01-01",
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("work_date", response.data)

    def test_filter_by_scope_fields_and_date_range(self):
        self.client.force_authenticate(user=self.admin)

        response = self.client.get(
            reverse("schedule-list"), {"department": self.department.pk}
        )
        self.assertEqual(response.data["count"], 1)

        response = self.client.get(
            reverse("schedule-list"), {"team": self.team.pk}
        )
        self.assertEqual(response.data["count"], 1)

        response = self.client.get(
            reverse("schedule-list"), {"shift_type": self.night_shift.pk}
        )
        self.assertEqual(response.data["count"], 1)

        response = self.client.get(
            reverse("schedule-list"), {"status": "PLANNED"}
        )
        self.assertEqual(response.data["count"], 2)

        response = self.client.get(
            reverse("schedule-list"),
            {"date_from": "2024-03-02", "date_to": "2024-03-31"},
        )
        self.assertEqual(response.data["count"], 0)

        response = self.client.get(
            reverse("schedule-list"), {"employee": self.employee.pk}
        )
        self.assertEqual(response.data["count"], 1)
