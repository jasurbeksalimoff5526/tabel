from datetime import date, datetime, time
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.core.cache import cache
from django.test import override_settings
from django.urls import reverse
from rest_framework.test import APITestCase

from accounts.models import User
from attendance.models import AbsenceRecord, AttendanceDaySegment, AttendanceRecord
from attendance.services import correct_attendance, create_absence, record_attendance, update_attendance
from departments.services import create_department
from employees.models import Employee, Position
from employees.services import create_employee
from schedules.models import CalendarDay
from schedules.services import create_calendar_day
from shifts.models import ShiftType
from shifts.services import create_shift_type
from teams.services import create_team

from . import services
from .models import EmployeeWorkHours, NormAdjustment, NormPeriod
from .tasks import recalculate_work_hours_batch_task

TZ = ZoneInfo("Asia/Tashkent")
D = Decimal


def january(day, hour):
    return datetime(2024, 1, day, hour, tzinfo=TZ)


class WorkHoursFixtures:
    def setUp(self):
        super().setUp()
        self.department = create_department(name="Operations", code="OPS")
        self.other_department = create_department(name="Office", code="OFF")
        self.team = create_team(name="Team A", department=self.department)
        position = Position.objects.create(name="Worker")
        self.user = User.objects.create_user(email="worker@example.com")
        self.other_user = User.objects.create_user(email="other@example.com")
        self.admin = User.objects.create_user(email="admin@example.com", role=User.Role.ADMIN)
        self.manager = User.objects.create_user(email="manager@example.com", role=User.Role.MANAGER)
        self.employee = create_employee(
            user=self.user, employee_no="E1", department=self.department, team=self.team,
            position=position, hire_date=date(2024, 1, 1), termination_date=date(2024, 12, 31),
            work_regime=Employee.WorkRegime.SHIFT,
        )
        self.other = create_employee(
            user=self.other_user, employee_no="E2", department=self.other_department,
            position=position, hire_date=date(2024, 1, 1),
            work_regime=Employee.WorkRegime.FIVE_DAY,
        )
        self.day = create_shift_type(
            name="Day", kind=ShiftType.Kind.DAY, start_time=time(8), end_time=time(20),
            planned_hours=D("11.50"), default_break_hours=D("0.50"),
        )
        self.night = create_shift_type(
            name="Night", kind=ShiftType.Kind.NIGHT, start_time=time(20), end_time=time(8),
            crosses_midnight=True, planned_hours=D("11.00"), default_break_hours=D("1.00"),
        )
        self.start, self.end = date(2024, 1, 1), date(2024, 1, 28)

    def norm(self, scope=NormPeriod.Scope.GLOBAL, hours="26.00", **kwargs):
        return services.create_norm_period(
            period_start=self.start, period_end=self.end, scope=scope,
            norm_hours=D(hours), **kwargs,
        )

    def attendance(self, day, *, employee=None, night=False, status=AttendanceRecord.Status.APPROVED):
        return record_attendance(
            employee=employee or self.employee, shift_type=self.night if night else self.day,
            work_date=date(2024, 1, day), check_in=january(day, 20 if night else 8),
            check_out=(datetime(2024, 2, 1, 8, tzinfo=TZ) if day == 31 else january(day + 1, 8))
            if night else january(day, 20), status=status,
        )

    def holiday(self, day):
        return create_calendar_day(date=date(2024, 1, day), day_type=CalendarDay.DayType.HOLIDAY)

    def calculate(self, employee=None):
        return services.calculate_employee_work_hours(
            employee=employee or self.employee, period_start=self.start, period_end=self.end
        )


class WorkHoursServiceTests(WorkHoursFixtures, APITestCase):
    def test_norm_scope_precedence_and_overlap(self):
        global_norm = self.norm(hours="100.00")
        department = self.norm(NormPeriod.Scope.DEPARTMENT, "90.00", department=self.department)
        team = self.norm(NormPeriod.Scope.TEAM, "80.00", team=self.team)
        employee = self.norm(NormPeriod.Scope.EMPLOYEE, "70.00", employee=self.employee)
        resolve = lambda: services.resolve_effective_norm_period(self.employee, self.start, self.end)
        self.assertEqual(resolve(), employee)
        services.delete_norm_period(employee)
        self.assertEqual(resolve(), team)
        services.delete_norm_period(team)
        self.assertEqual(resolve(), department)
        services.delete_norm_period(department)
        self.assertEqual(resolve(), global_norm)
        with self.assertRaises(services.WorkHoursValidationError):
            services.create_norm_period(
                period_start=date(2024, 1, 20), period_end=date(2024, 2, 5),
                scope=NormPeriod.Scope.GLOBAL, norm_hours=D("1.00"),
            )
        for scope, targets in (
            (NormPeriod.Scope.GLOBAL, {"employee": self.employee}),
            (NormPeriod.Scope.TEAM, {}),
            (NormPeriod.Scope.EMPLOYEE, {"employee": self.employee, "team": self.team}),
            (NormPeriod.Scope.DEPARTMENT, {"team": self.team}),
        ):
            with self.subTest(scope=scope), self.assertRaises(services.WorkHoursValidationError):
                self.norm(scope, **targets)
        with self.assertRaises(services.WorkHoursValidationError):
            services.update_norm_period(global_norm, period_end=date(2023, 12, 31))

    def test_employment_boundaries_and_pre_holiday(self):
        self.employee.hire_date = date(2024, 1, 2)
        self.employee.termination_date = date(2024, 1, 5)
        self.employee.save()
        self.holiday(5)
        metrics = services.calculate_individual_norm(self.employee, self.start, date(2024, 1, 7))
        self.assertEqual(metrics["individual_norm_hours"], D("20.00"))
        self.assertEqual((metrics["work_period_days"], metrics["rest_days"]), (4, 1))
        self.assertEqual(services.calculate_individual_norm(
            self.employee, date(2023, 12, 1), date(2023, 12, 31)
        )["individual_norm_hours"], D("0.00"))
        office = services.calculate_individual_norm(self.other, self.start, date(2024, 1, 7))
        self.assertEqual(office["individual_norm_hours"], D("31.00"))
        self.assertEqual(office["rest_days"], 3)

    def test_six_approved_absences_and_inactive_absences(self):
        for index, kind in enumerate(AbsenceRecord.AbsenceType, 1):
            create_absence(employee=self.employee, absence_type=kind,
                           start_date=date(2024, 1, index), end_date=date(2024, 1, index),
                           status=AbsenceRecord.Status.APPROVED)
        for day, state in ((8, AbsenceRecord.Status.PENDING), (9, AbsenceRecord.Status.REJECTED)):
            create_absence(employee=self.employee, absence_type=AbsenceRecord.AbsenceType.VACATION,
                           start_date=date(2024, 1, day), end_date=date(2024, 1, day), status=state)
        metrics = services.calculate_individual_norm(self.employee, self.start, date(2024, 1, 9))
        self.assertEqual(metrics["individual_norm_hours"], D("14.00"))
        for field in ("vacation_days", "maternity_days", "sick_leave_days", "other_excused_days",
                      "unexcused_days", "admin_leave_days"):
            self.assertEqual(metrics[field], 1)

    def test_month_boundary_and_superseded_aggregation(self):
        create_calendar_day(date=date(2024, 2, 1), day_type=CalendarDay.DayType.HOLIDAY)
        original = self.attendance(31, night=True)
        correction = correct_attendance(original, check_out=datetime(2024, 2, 1, 7, tzinfo=TZ))
        jan, _ = services.aggregate_actual_hours(self.employee, date(2024, 1, 1), date(2024, 1, 31))
        feb, _ = services.aggregate_actual_hours(self.employee, date(2024, 2, 1), date(2024, 2, 29))
        self.assertEqual(jan["actual_total_hours"], D("4.00"))
        self.assertEqual((feb["actual_total_hours"], feb["actual_holiday_hours"]), (D("7.00"), D("7.00")))
        update_attendance(correction, status=AttendanceRecord.Status.APPROVED)
        feb, _ = services.aggregate_actual_hours(self.employee, date(2024, 2, 1), date(2024, 2, 29))
        self.assertEqual((feb["actual_total_hours"], feb["actual_holiday_hours"]), (D("6.00"), D("6.00")))
        self.attendance(10, status=AttendanceRecord.Status.CONFIRMED)
        self.assertEqual(services.aggregate_actual_hours(
            self.employee, self.start, date(2024, 1, 10)
        )[0]["actual_total_hours"], D("0.00"))

    def test_weekly_distribution_and_lifecycle(self):
        self.norm()
        for day in (1, 8, 15, 22):
            self.attendance(day)
        summary = self.calculate()
        self.assertEqual((summary.actual_total_hours, summary.excess_hours), (D("46.00"), D("20.00")))
        adjustment = summary.norm_adjustment
        self.assertEqual([line.deducted_hours for line in adjustment.lines.all()], [D("5.00")] * 4)
        self.assertEqual(summary.adjusted_total_hours, D("26.00"))
        services.recalculate_employee_work_hours(summary)
        services.apply_norm_adjustment(adjustment, applied_by=self.admin)
        with self.assertRaises(services.WorkHoursValidationError):
            services.recalculate_employee_work_hours(summary)
        with self.assertRaises(services.WorkHoursValidationError):
            services.set_manual_norm_adjustment(summary, deductions=[])
        summary = services.approve_employee_work_hours(summary, approved_by=self.admin)
        with self.assertRaises(services.WorkHoursValidationError):
            services.recalculate_employee_work_hours(summary)
        summary = services.lock_employee_work_hours(summary, locked_by=self.manager)
        with self.assertRaises(services.WorkHoursValidationError):
            services.recalculate_employee_work_hours(summary)
        self.assertEqual(summary.status, EmployeeWorkHours.Status.LOCKED)

    def test_rounding_remainder_and_redistribution(self):
        self.end = date(2024, 1, 21)
        self.norm(hours="34.48")
        for day in (1, 8, 15):
            self.attendance(day)
        summary = self.calculate()
        self.assertEqual(
            [(line.segment_date, line.deducted_hours) for line in summary.norm_adjustment.lines.all()],
            [(date(2024, 1, 1), D("0.01")), (date(2024, 1, 8), D("0.01"))],
        )

    def test_holiday_protection_and_priority_redistribution(self):
        self.end = date(2024, 1, 21)
        self.norm(hours="10.00")
        self.holiday(1)
        self.attendance(1)
        self.attendance(8)
        self.attendance(15, night=True)
        summary = self.calculate()
        adjustment = summary.norm_adjustment
        lines = list(adjustment.lines.all())
        self.assertTrue(all(line.segment_date != self.start for line in lines))
        self.assertEqual(lines[0].deducted_hours, D("10.50"))
        self.assertTrue(summary.night_deducted)
        holiday_segment = AttendanceDaySegment.objects.get(segment_date=self.start)
        with self.assertRaises(services.WorkHoursValidationError):
            services.set_manual_norm_adjustment(summary, deductions={holiday_segment.pk: D("1.00")})
        manual = services.set_manual_norm_adjustment(
            summary, deductions={holiday_segment.pk: D("1.00")}, allow_holiday_deduction=True
        )
        self.assertEqual(manual.lines.get().deducted_holiday_hours, D("1.00"))
        summary.refresh_from_db()
        self.assertEqual(summary.adjusted_holiday_hours, D("10.50"))
        with self.assertRaises(services.WorkHoursValidationError):
            services.set_manual_norm_adjustment(summary, deductions={holiday_segment.pk: D("11.50")},
                                               allow_holiday_deduction=True)

    def test_under_norm_and_unabsorbed_holiday(self):
        self.norm(hours="100.00")
        self.attendance(1)
        summary = self.calculate()
        self.assertEqual((summary.deficit_hours, summary.excess_hours), (D("88.50"), D("0.00")))
        self.assertTrue(summary.under_norm)
        self.assertEqual(summary.adjusted_total_hours, summary.actual_total_hours)
        self.holiday(1)
        # Existing attendance snapshots retain their holiday classification.
        self.norm_period = NormPeriod.objects.get()
        services.update_norm_period(self.norm_period, norm_hours=D("0.00"))
        self.holiday(2)
        self.attendance(2)
        summary = services.recalculate_employee_work_hours(summary)
        self.assertEqual(summary.unabsorbed_excess_hours, D("12.50"))
        self.assertFalse(summary.norm_adjustment.lines.filter(deducted_holiday_hours__gt=0).exists())


@override_settings(WORK_HOURS_CACHE_ENABLED=False)
class WorkHoursAPITests(WorkHoursFixtures, APITestCase):
    def norm_payload(self):
        return dict(period_start=self.start.isoformat(), period_end=self.end.isoformat(),
                    scope="GLOBAL", norm_hours="26.00")

    def calculate_payload(self, employee=None):
        return dict(employee=(employee or self.employee).pk, period_start=self.start.isoformat(),
                    period_end=self.end.isoformat())

    def test_norm_period_crud_validation_and_filters(self):
        self.client.force_authenticate(self.admin)
        url = reverse("norm-period-list")
        response = self.client.post(url, self.norm_payload(), format="json")
        self.assertEqual(response.status_code, 201, response.data)
        detail = reverse("norm-period-detail", args=[response.data["id"]])
        self.assertEqual(self.client.get(detail).status_code, 200)
        self.assertEqual(self.client.put(detail, self.norm_payload(), format="json").status_code, 200)
        self.assertEqual(self.client.patch(detail, {"norm_hours": "25.00"}, format="json").status_code, 200)
        response = self.client.post(url, {**self.norm_payload(), "scope": "TEAM"}, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertIn("scope", response.data)
        response = self.client.post(url, {**self.norm_payload(), "period_start": "2024-01-10"}, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertIn("period_start", response.data)
        response = self.client.post(url, {
            **self.norm_payload(), "scope": "TEAM", "team": self.team.pk,
        }, format="json")
        self.assertEqual(response.status_code, 201, response.data)
        for params in ({"scope": "TEAM"}, {"team": self.team.pk},
                       {"period_start": self.start.isoformat(), "scope": "TEAM"}):
            self.assertEqual(self.client.get(url, params).data["count"], 1)
        self.assertEqual(self.client.delete(detail).status_code, 204)

    def test_draft_summary_crud_and_batch(self):
        self.client.force_authenticate(self.manager)
        url = reverse("work-hours-list")
        response = self.client.post(url, self.calculate_payload(), format="json")
        self.assertEqual(response.status_code, 201, response.data)
        detail = reverse("work-hours-detail", args=[response.data["id"]])
        self.assertEqual(response.data["status"], "DRAFT")
        self.assertEqual(self.client.get(detail).status_code, 200)
        self.assertEqual(self.client.put(detail, self.calculate_payload(), format="json").status_code, 200)
        self.assertEqual(self.client.patch(detail, {"period_end": "2024-01-27"}, format="json").status_code, 200)
        self.assertEqual(self.client.delete(detail).status_code, 204)
        response = self.client.post(reverse("work-hours-calculate"), self.calculate_payload(), format="json")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["status"], "CALCULATED")
        self.assertTrue(response.data["under_norm"])
        self.assertEqual(response.data["actual"], response.data["adjusted"])
        self.assertEqual(response.data["actual"]["total"], "0.00")
        detail = reverse("work-hours-detail", args=[response.data["id"]])
        self.assertEqual(self.client.patch(detail, {"period_end": "2024-01-27"}, format="json").status_code, 400)
        self.assertEqual(self.client.post(reverse("work-hours-recalculate", args=[response.data["id"]]),
                                          {}, format="json").status_code, 200)
        batch = dict(employees=[self.employee.pk, self.other.pk],
                     period_start=self.start.isoformat(), period_end=self.end.isoformat())
        with patch("work_hours.views.recalculate_work_hours_batch_task.delay",
                   return_value=SimpleNamespace(id="batch-task")) as enqueue:
            for name in ("work-hours-calculate-batch", "work-hours-recalculate-batch"):
                response = self.client.post(reverse(name), batch, format="json")
                self.assertEqual(response.status_code, 202, response.data)
                self.assertEqual(response.data["task_id"], "batch-task")
            enqueue.assert_called_with(batch["employees"], batch["period_start"],
                                       batch["period_end"], "1.00")
        ids = recalculate_work_hours_batch_task.run(
            batch["employees"], batch["period_start"], batch["period_end"], "1.00"
        )
        self.assertEqual(len(ids), 2)
        response = self.client.post(reverse("work-hours-calculate-batch"),
                                    {**batch, "employees": [self.employee.pk] * 2}, format="json")
        self.assertEqual(response.status_code, 400)
        response = self.client.post(reverse("work-hours-calculate"),
                                    {**self.calculate_payload(), "period_end": "2023-12-31"}, format="json")
        self.assertEqual(response.status_code, 400)

    def test_adjustment_actions_and_summary_approval(self):
        self.norm(hours="0.00")
        self.holiday(1)
        self.attendance(1)
        self.attendance(8)
        self.client.force_authenticate(self.manager)
        response = self.client.post(reverse("work-hours-calculate"), self.calculate_payload(), format="json")
        self.assertEqual(response.status_code, 200, response.data)
        summary_id = response.data["id"]
        adjustment_id = response.data["norm_adjustment"]["id"]
        self.assertEqual(response.data["actual"]["holiday"], "11.50")
        self.assertEqual(response.data["adjusted"]["holiday"], "11.50")
        self.assertEqual(self.client.post(reverse("work-hours-approve", args=[summary_id])).status_code, 400)
        segment = AttendanceDaySegment.objects.get(segment_date=self.start)
        payload = {"work_hours": summary_id, "deductions": [
            {"attendance_segment": segment.pk, "deducted_hours": "1.00"}
        ]}
        response = self.client.post(reverse("norm-adjustment-manual"), payload, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertIn("allow_holiday_deduction", response.data)
        response = self.client.post(reverse("norm-adjustment-manual"),
                                    {**payload, "allow_holiday_deduction": True}, format="json")
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data["mode"], "MANUAL")
        self.assertEqual(response.data["lines"][0]["deducted_holiday_hours"], "1.00")
        detail = reverse("norm-adjustment-detail", args=[adjustment_id])
        self.assertEqual(self.client.get(detail).status_code, 200)
        response = self.client.post(reverse("norm-adjustment-auto"), {"work_hours": summary_id}, format="json")
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data["mode"], "AUTO")
        response = self.client.patch(detail, {"mode": "MANUAL", **{
            key: value for key, value in payload.items() if key != "work_hours"
        }, "allow_holiday_deduction": True}, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        response = self.client.post(reverse("norm-adjustment-apply", args=[adjustment_id]))
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["applied_by"], self.manager.pk)
        self.assertEqual(self.client.patch(detail, {"mode": "AUTO"}, format="json").status_code, 400)
        self.assertEqual(self.client.delete(detail).status_code, 400)
        self.assertEqual(self.client.post(reverse("work-hours-recalculate", args=[summary_id])).status_code, 400)
        response = self.client.post(reverse("work-hours-approve", args=[summary_id]))
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["status"], "APPROVED")
        response = self.client.post(reverse("work-hours-lock", args=[summary_id]))
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["locked_by"], self.manager.pk)
        self.assertEqual(self.client.post(reverse("work-hours-recalculate", args=[summary_id])).status_code, 400)

    def test_adjustment_crud_and_unprotected_segment_validation(self):
        self.norm(hours="0.00")
        self.attendance(1)
        summary = self.calculate()
        adjustment = summary.norm_adjustment
        segment = AttendanceDaySegment.objects.get(segment_date=self.start)
        self.client.force_authenticate(self.admin)
        detail = reverse("norm-adjustment-detail", args=[adjustment.pk])
        payload = {
            "work_hours": summary.pk, "mode": "MANUAL",
            "deductions": [{"attendance_segment": segment.pk, "deducted_hours": "2.00"}],
        }
        response = self.client.put(detail, payload, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["deducted_hours"], "2.00")
        response = self.client.patch(detail, {
            "mode": "MANUAL",
            "deductions": [{"attendance_segment": segment.pk, "deducted_hours": "12.00"}],
        }, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.client.delete(detail).status_code, 204)
        summary.refresh_from_db()
        self.assertEqual(summary.adjusted_total_hours, summary.actual_total_hours)
        self.assertEqual(summary.unabsorbed_excess_hours, summary.excess_hours)
        response = self.client.post(reverse("norm-adjustment-list"), payload, format="json")
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data["mode"], "MANUAL")
        self.assertEqual(self.client.post(reverse("work-hours-approve", args=[summary.pk])).status_code, 400)

    def test_roles_scoping_and_filters(self):
        self.norm(hours="0.00")
        self.attendance(1)
        self.attendance(2, employee=self.other)
        mine, theirs = self.calculate(), self.calculate(self.other)
        urls = ("norm-period", "work-hours", "norm-adjustment")
        for name in urls:
            self.assertEqual(self.client.get(reverse(name + "-list")).status_code, 401)
        for user in (self.admin, self.manager):
            self.client.force_authenticate(user)
            for name, count in (("work-hours", 2), ("norm-adjustment", 2)):
                self.assertEqual(self.client.get(reverse(name + "-list")).data["count"], count)
                for params in ({"employee": self.employee.pk}, {"department": self.department.pk},
                               {"team": self.team.pk}):
                    self.assertEqual(self.client.get(reverse(name + "-list"), params).data["count"], 1)
                self.assertEqual(self.client.get(reverse(name + "-list"), {
                    "period_start": self.start.isoformat(), "period_end": self.end.isoformat()
                }).data["count"], 2)
            self.assertEqual(self.client.get(reverse("work-hours-list"), {"status": "CALCULATED"}).data["count"], 2)
            self.assertEqual(self.client.get(reverse("norm-adjustment-list"), {"status": "DRAFT"}).data["count"], 2)
        self.client.force_authenticate(self.user)
        self.assertEqual(self.client.get(reverse("work-hours-list")).data["count"], 1)
        self.assertEqual(self.client.get(reverse("norm-adjustment-list")).data["count"], 1)
        self.assertEqual(self.client.get(reverse("work-hours-detail", args=[theirs.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("norm-adjustment-detail", args=[theirs.norm_adjustment.pk])).status_code, 404)
        for name, pk in (("norm-period", NormPeriod.objects.get().pk), ("work-hours", mine.pk),
                         ("norm-adjustment", mine.norm_adjustment.pk)):
            self.assertEqual(self.client.post(reverse(name + "-list"), {}, format="json").status_code, 403)
            self.assertEqual(self.client.patch(reverse(name + "-detail", args=[pk]), {}, format="json").status_code, 403)
            self.assertEqual(self.client.delete(reverse(name + "-detail", args=[pk])).status_code, 403)
        for name, args in (("work-hours-calculate", []), ("work-hours-recalculate", [mine.pk]),
                           ("work-hours-approve", [mine.pk]), ("work-hours-lock", [mine.pk]),
                           ("norm-adjustment-auto", []), ("norm-adjustment-manual", []),
                           ("norm-adjustment-apply", [mine.norm_adjustment.pk])):
            self.assertEqual(self.client.post(reverse(name, args=args), {}, format="json").status_code, 403)


class WorkHoursCacheTests(WorkHoursFixtures, APITestCase):
    def test_cache_is_scoped_and_invalidated_after_commit(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.norm(hours="0.00")
        self.attendance(1)
        mine = self.calculate()
        self.calculate(self.other)
        self.client.force_authenticate(self.user)
        url = reverse("work-hours-list")
        first = self.client.get(url)
        self.assertEqual(first.data["count"], 1)
        with patch("work_hours.views.EmployeeWorkHoursViewSet.get_queryset", side_effect=AssertionError):
            self.assertEqual(self.client.get(url).data, first.data)
        self.client.force_authenticate(self.manager)
        self.assertEqual(self.client.get(url).data["count"], 2)
        with self.captureOnCommitCallbacks(execute=True):
            services.apply_norm_adjustment(mine.norm_adjustment, applied_by=self.manager)
        self.client.force_authenticate(self.user)
        result = self.client.get(url).data["results"][0]
        self.assertEqual(result["norm_adjustment"]["status"], "APPLIED")
