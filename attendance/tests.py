from datetime import date, datetime, time
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from accounts.models import User
from departments.services import create_department
from employees.models import Position
from employees.services import create_employee
from schedules.models import CalendarDay
from schedules.services import create_calendar_day
from shifts.models import ShiftType
from shifts.services import create_shift_type
from teams.services import create_team

from .models import AbsenceRecord, AttendanceRecord
from .selectors import get_employee_segments_for_period
from .services import (
    AttendanceValidationError,
    correct_attendance,
    create_absence,
    record_attendance,
    update_absence,
    update_attendance,
)

TZ = ZoneInfo("Asia/Tashkent")


def local(year, month, day, hour):
    return datetime(year, month, day, hour, tzinfo=TZ)


class AttendanceFixtures:
    def setUp(self):
        super().setUp()
        self.department = create_department(name="Operations", code="OPS")
        self.other_department = create_department(name="Office", code="OFF")
        self.team = create_team(name="Team", department=self.department)
        position = Position.objects.create(name="Worker", code="W")
        exempt = Position.objects.create(name="Exempt", code="E", meal_break_exempt=True)
        self.user = User.objects.create_user(email="worker@example.com", password="x")
        self.other_user = User.objects.create_user(email="other@example.com", password="x")
        self.admin = User.objects.create_user(
            email="admin@example.com", password="x", role=User.Role.ADMIN
        )
        self.manager = User.objects.create_user(
            email="manager@example.com", password="x", role=User.Role.MANAGER
        )
        self.employee = create_employee(
            user=self.user, employee_no="E1", department=self.department,
            team=self.team, position=position, hire_date=date(2024, 1, 1),
            termination_date=date(2024, 12, 31),
        )
        self.other = create_employee(
            user=self.other_user, employee_no="E2", department=self.other_department,
            position=exempt, hire_date=date(2024, 1, 1),
        )
        self.day = create_shift_type(
            name="Day", kind=ShiftType.Kind.DAY, start_time=time(8),
            end_time=time(20), planned_hours=Decimal("11.50"),
            default_break_hours=Decimal("0.50"),
        )
        self.night = create_shift_type(
            name="Night", kind=ShiftType.Kind.NIGHT, start_time=time(20),
            end_time=time(8), crosses_midnight=True, planned_hours=Decimal("11.00"),
            default_break_hours=Decimal("1.00"),
        )

    def attendance(self, **kwargs):
        values = dict(
            employee=self.employee, shift_type=self.day, work_date=date(2024, 1, 10),
            check_in=local(2024, 1, 10, 8), check_out=local(2024, 1, 10, 20),
        )
        values.update(kwargs)
        return record_attendance(**values)

    def absence(self, **kwargs):
        values = dict(
            employee=self.employee, absence_type=AbsenceRecord.AbsenceType.VACATION,
            start_date=date(2024, 2, 10), end_date=date(2024, 2, 12),
        )
        values.update(kwargs)
        return create_absence(**values)


class AttendanceServiceTests(AttendanceFixtures, APITestCase):
    def test_day_exempt_and_office_hours(self):
        day = self.attendance()
        self.assertEqual((day.worked_hours, day.break_hours), (Decimal("11.50"), Decimal("0.50")))
        exempt = self.attendance(employee=self.other)
        self.assertEqual((exempt.worked_hours, exempt.break_hours), (Decimal("12.00"), Decimal("0.00")))
        office = create_shift_type(
            name="Office", kind=ShiftType.Kind.DAY, start_time=time(8),
            end_time=time(17), planned_hours=Decimal("8.00"),
            default_break_hours=Decimal("1.00"),
        )
        record = self.attendance(
            shift_type=office, work_date=date(2024, 1, 11),
            check_in=local(2024, 1, 11, 8), check_out=local(2024, 1, 11, 17),
        )
        self.assertEqual(record.worked_hours, Decimal("8.00"))
        self.assertEqual(record.day_hours, Decimal("8.00"))

    def test_night_month_and_holiday_segments(self):
        create_calendar_day(date=date(2024, 2, 1), day_type=CalendarDay.DayType.HOLIDAY)
        record = self.attendance(
            shift_type=self.night, work_date=date(2024, 1, 31),
            check_in=local(2024, 1, 31, 20), check_out=local(2024, 2, 1, 8),
            status=AttendanceRecord.Status.APPROVED,
        )
        self.assertEqual(
            (record.worked_hours, record.day_hours, record.evening_hours, record.night_hours),
            (Decimal("11.00"), Decimal("2.00"), Decimal("2.00"), Decimal("7.00")),
        )
        jan = list(get_employee_segments_for_period(self.employee, date(2024, 1, 1), date(2024, 1, 31)))
        feb = list(get_employee_segments_for_period(self.employee, date(2024, 2, 1), date(2024, 2, 29)))
        self.assertEqual(len(jan), 1)
        self.assertEqual(len(feb), 1)
        self.assertEqual((jan[0].worked_hours, jan[0].holiday_hours), (Decimal("4.00"), Decimal("0.00")))
        self.assertEqual((feb[0].worked_hours, feb[0].holiday_hours), (Decimal("7.00"), Decimal("7.00")))
        self.assertEqual(feb[0].night_hours, Decimal("5.00"))

    def test_exempt_night(self):
        record = self.attendance(
            employee=self.other, shift_type=self.night, work_date=date(2024, 1, 31),
            check_in=local(2024, 1, 31, 20), check_out=local(2024, 2, 1, 8),
        )
        self.assertEqual((record.worked_hours, record.night_hours, record.break_hours),
                         (Decimal("12.00"), Decimal("8.00"), Decimal("0.00")))
        self.assertFalse(get_employee_segments_for_period(self.other, date(2024, 1, 1), date(2024, 2, 2)).exists())

    def test_attendance_immutability(self):
        for index, state in enumerate(AttendanceRecord.Status):
            day = 10 + index
            record = self.attendance(
                work_date=date(2024, 1, day), check_in=local(2024, 1, day, 8),
                check_out=local(2024, 1, day, 20), status=state,
            )
            if state in (AttendanceRecord.Status.APPROVED, AttendanceRecord.Status.LOCKED):
                with self.assertRaises(AttendanceValidationError):
                    update_attendance(record, notes="changed")
            else:
                self.assertEqual(update_attendance(record, notes="changed").notes, "changed")

    def test_correction_preserves_original_and_replaces_approved_segments(self):
        original = self.attendance(status=AttendanceRecord.Status.APPROVED)
        correction = correct_attendance(original, check_out=local(2024, 1, 10, 19))
        original.refresh_from_db()
        self.assertEqual(original.worked_hours, Decimal("11.50"))
        self.assertEqual(correction.supersedes_id, original.pk)
        segments = get_employee_segments_for_period(self.employee, date(2024, 1, 10), date(2024, 1, 10))
        self.assertEqual(list(segments.values_list("attendance_record_id", flat=True)), [original.pk])
        with self.assertRaises(AttendanceValidationError):
            correct_attendance(original)
        update_attendance(correction, status=AttendanceRecord.Status.APPROVED)
        self.assertEqual(list(segments.values_list("attendance_record_id", flat=True)), [correction.pk])
        correction.refresh_from_db()
        self.assertEqual(correction.worked_hours, Decimal("10.50"))

    def test_employment_boundaries(self):
        for day in (date(2023, 12, 31), date(2025, 1, 1)):
            with self.assertRaises(AttendanceValidationError):
                self.attendance(work_date=day, check_in=datetime.combine(day, time(8), TZ),
                                check_out=datetime.combine(day, time(20), TZ))
            with self.assertRaises(AttendanceValidationError):
                self.absence(start_date=day, end_date=day)
        for day in (date(2024, 1, 1), date(2024, 12, 31)):
            self.absence(start_date=day, end_date=day)

    def test_absence_types_and_overlap(self):
        for index, kind in enumerate(AbsenceRecord.AbsenceType):
            day = date(2024, 3, index + 1)
            record = self.absence(absence_type=kind, start_date=day, end_date=day)
            self.assertEqual(record.absence_type, kind)
        with self.assertRaises(AttendanceValidationError):
            self.absence(start_date=date(2024, 3, 2), end_date=date(2024, 3, 8))
        with self.assertRaises(AttendanceValidationError):
            update_absence(record, start_date=date(2024, 3, 1))
        with self.assertRaises(AttendanceValidationError):
            self.absence(start_date=date(2024, 4, 2), end_date=date(2024, 4, 1))

    def test_attendance_absence_conflicts_both_directions(self):
        self.absence(start_date=date(2024, 2, 1), end_date=date(2024, 2, 1))
        with self.assertRaises(AttendanceValidationError):
            self.attendance(shift_type=self.night, work_date=date(2024, 1, 31),
                            check_in=local(2024, 1, 31, 20), check_out=local(2024, 2, 1, 8))
        self.attendance(shift_type=self.night, work_date=date(2024, 1, 30),
                        check_in=local(2024, 1, 30, 20), check_out=local(2024, 1, 31, 8))
        with self.assertRaises(AttendanceValidationError):
            self.absence(start_date=date(2024, 1, 31), end_date=date(2024, 1, 31))


class AttendanceAPITests(AttendanceFixtures, APITestCase):
    def payload(self):
        return dict(employee=self.employee.pk, shift_type=self.day.pk, work_date="2024-01-10",
                    check_in="2024-01-10T08:00:00+05:00", check_out="2024-01-10T20:00:00+05:00")

    def leave_payload(self):
        return dict(employee=self.employee.pk, absence_type="ot",
                    start_date="2024-02-10", end_date="2024-02-12")

    def test_attendance_crud_and_immutability(self):
        self.client.force_authenticate(self.manager)
        response = self.client.post(reverse("attendance-list"), self.payload(), format="json")
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        self.assertEqual(response.data["worked_hours"], "11.50")
        self.assertEqual(response.data["day_segments"][0]["segment_date"], "2024-01-10")
        url = reverse("attendance-detail", args=[response.data["id"]])
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertEqual(self.client.put(url, self.payload(), format="json").status_code, 200)
        self.assertEqual(self.client.patch(url, {"status": "CONFIRMED"}, format="json").status_code, 200)
        self.assertEqual(self.client.patch(url, {"status": "APPROVED"}, format="json").status_code, 200)
        self.assertEqual(self.client.patch(url, {"notes": "x"}, format="json").status_code, 400)
        self.assertEqual(self.client.delete(url).status_code, 400)
        response = self.client.post(
            reverse("attendance-correct", args=[AttendanceRecord.objects.get().pk]),
            {"check_out": "2024-01-10T19:00:00+05:00"}, format="json",
        )
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data["status"], "DRAFT")
        self.assertEqual(self.client.delete(reverse("attendance-detail", args=[response.data["id"]])).status_code, 204)

    def test_absence_crud_and_transitions(self):
        self.client.force_authenticate(self.admin)
        response = self.client.post(reverse("absence-list"), self.leave_payload(), format="json")
        self.assertEqual(response.status_code, 201, response.data)
        pk = response.data["id"]
        url = reverse("absence-detail", args=[pk])
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertEqual(self.client.put(url, self.leave_payload(), format="json").status_code, 200)
        self.assertEqual(self.client.patch(url, {"reason": "test"}, format="json").status_code, 200)
        response = self.client.post(reverse("absence-approve", args=[pk]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["approved_by"], self.admin.pk)
        self.assertEqual(self.client.post(reverse("absence-reject", args=[pk])).status_code, 400)
        self.assertEqual(self.client.post(reverse("absence-cancel", args=[pk])).status_code, 200)
        self.assertEqual(self.client.patch(url, {"reason": "x"}, format="json").status_code, 400)
        response = self.client.post(reverse("absence-list"), self.leave_payload(), format="json")
        pk = response.data["id"]
        self.assertEqual(self.client.post(reverse("absence-reject", args=[pk])).status_code, 200)
        response = self.client.post(reverse("absence-list"), self.leave_payload(), format="json")
        self.assertEqual(self.client.delete(reverse("absence-detail", args=[response.data["id"]])).status_code, 204)

    def test_roles_and_scoping(self):
        own = self.attendance()
        other = self.attendance(employee=self.other)
        own_absence = self.absence()
        other_absence = self.absence(employee=self.other)
        self.assertEqual(self.client.get(reverse("attendance-list")).status_code, 401)
        for user in (self.admin, self.manager):
            self.client.force_authenticate(user)
            self.assertEqual(self.client.get(reverse("attendance-list")).data["count"], 2)
            self.assertEqual(self.client.get(reverse("absence-list")).data["count"], 2)
        self.client.force_authenticate(self.user)
        for name, mine, theirs, payload in (
            ("attendance", own, other, self.payload()),
            ("absence", own_absence, other_absence, self.leave_payload()),
        ):
            self.assertEqual(self.client.get(reverse(name + "-list")).data["count"], 1)
            self.assertEqual(self.client.get(reverse(name + "-detail", args=[theirs.pk])).status_code, 404)
            self.assertEqual(self.client.post(reverse(name + "-list"), payload, format="json").status_code, 403)
            url = reverse(name + "-detail", args=[mine.pk])
            self.assertEqual(self.client.patch(url, {}, format="json").status_code, 403)
            self.assertEqual(self.client.delete(url).status_code, 403)
        self.assertEqual(self.client.post(reverse("absence-approve", args=[own_absence.pk])).status_code, 403)

    def test_filters_and_validation(self):
        self.attendance()
        self.attendance(employee=self.other, shift_type=self.night, status=AttendanceRecord.Status.CONFIRMED)
        self.absence()
        self.absence(employee=self.other, absence_type=AbsenceRecord.AbsenceType.SICK_LEAVE)
        self.client.force_authenticate(self.manager)
        for params in (
            {"employee": self.employee.pk}, {"department": self.department.pk},
            {"team": self.team.pk}, {"shift_type": self.day.pk}, {"status": "CONFIRMED"},
        ):
            self.assertEqual(self.client.get(reverse("attendance-list"), params).data["count"], 1)
        self.assertEqual(self.client.get(reverse("attendance-list"), {"date_from": "2024-01-11"}).data["count"], 0)
        for params in (
            {"employee": self.employee.pk}, {"department": self.department.pk},
            {"absence_type": "bl"},
        ):
            self.assertEqual(self.client.get(reverse("absence-list"), params).data["count"], 1)
        self.assertEqual(self.client.get(reverse("absence-list"), {"date_from": "2024-02-12", "date_to": "2024-02-13"}).data["count"], 2)
        response = self.client.post(reverse("absence-list"), self.leave_payload(), format="json")
        self.assertEqual(response.status_code, 400)
        self.assertIn("start_date", response.data)
        payload = self.payload()
        payload.update(work_date="2025-01-01", check_in="2025-01-01T08:00:00+05:00",
                       check_out="2025-01-01T20:00:00+05:00")
        response = self.client.post(reverse("attendance-list"), payload, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertIn("work_date", response.data)
