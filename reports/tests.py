from datetime import date, datetime
from decimal import Decimal
from io import BytesIO

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from openpyxl import load_workbook
from rest_framework.test import APITestCase

from accounts.models import User
from attendance.models import AbsenceRecord, AttendanceRecord
from attendance.selectors import (
    get_employee_absences_for_period,
    get_employee_segments_for_period,
)
from attendance.services import correct_attendance, create_absence, update_attendance
from departments.services import create_department
from employees.models import Position
from employees.services import create_employee
from schedules.models import CalendarDay
from schedules.selectors import get_day_type
from schedules.services import create_calendar_day
from teams.services import create_team
from work_hours import services as work_hours_services
from work_hours.tests import TZ, WorkHoursFixtures

from . import selectors, services
from .exporters import XLSX_CONTENT_TYPE, export_tabel_workbook

D = Decimal
PARTS = ("total", "day", "evening", "night", "holiday")


class ReportFixtures(WorkHoursFixtures):
    def matrix(self, user=None, **filters):
        employees = selectors.get_report_employees(
            user or self.admin, period_start=self.start, period_end=self.end, **filters
        )
        return services.build_tabel_matrix(
            employees, period_start=self.start, period_end=self.end
        )

    def row(self, employee=None):
        employee = employee or self.employee
        return next(
            row for row in self.matrix()["rows"] if row["employee"].pk == employee.pk
        )

    def cell(self, row, day):
        return next(cell for cell in row["cells"] if cell["date"] == day)

    def absence(self, first, last=None, *, kind=AbsenceRecord.AbsenceType.VACATION,
                status=AbsenceRecord.Status.APPROVED, employee=None):
        return create_absence(
            employee=employee or self.employee, absence_type=kind,
            start_date=date(2024, 1, first), end_date=date(2024, 1, last or first),
            status=status,
        )

    def excess_summary(self):
        """46.00h worked against a 26.00h norm: 5.00h deducted from each shift."""
        self.norm()
        for day in (1, 8, 15, 22):
            self.attendance(day)
        return self.calculate()

    def approved_summary(self):
        summary = self.excess_summary()
        work_hours_services.apply_norm_adjustment(
            summary.norm_adjustment, applied_by=self.admin
        )
        return work_hours_services.approve_employee_work_hours(
            summary, approved_by=self.admin
        )

    def assert_reconciles(self, matrix):
        for row in matrix["rows"]:
            for view in ("actual", "adjusted", "display"):
                for part in PARTS:
                    self.assertEqual(
                        sum((cell[view][part] for cell in row["cells"]), D("0.00")),
                        row["totals"][view][part],
                    )


class ReportSelectorTests(ReportFixtures, APITestCase):
    def test_calendar_matches_schedule_selector(self):
        self.holiday(2)
        create_calendar_day(
            date=date(2024, 1, 6), day_type=CalendarDay.DayType.WORKDAY
        )
        create_calendar_day(
            date=date(2024, 1, 9), day_type=CalendarDay.DayType.HOLIDAY, is_active=False
        )
        with self.assertNumQueries(1):
            days = selectors.get_calendar_days(self.start, self.end)
        self.assertEqual(len(days), 28)
        for day in days:
            self.assertEqual(day["day_type"], get_day_type(day["date"]))

    def test_bulk_sources_match_per_employee_selectors(self):
        original = self.attendance(3)
        correction = correct_attendance(
            original, check_out=datetime(2024, 1, 3, 18, tzinfo=TZ)
        )
        update_attendance(correction, status=AttendanceRecord.Status.APPROVED)
        self.attendance(4, status=AttendanceRecord.Status.CONFIRMED)
        self.attendance(5, employee=self.other)
        self.attendance(28, night=True)
        self.absence(10, 12)
        self.absence(15, employee=self.other)
        period = (self.start, self.end)
        employees = [self.employee, self.other]
        segments = selectors.get_segments_by_employee(employees, *period)
        absences = selectors.get_approved_absences_by_employee(employees, *period)
        for employee in employees:
            self.assertEqual(
                [(row["segment_date"], row["worked_hours"]) for row in segments[employee.pk]],
                list(get_employee_segments_for_period(employee, *period).values_list(
                    "segment_date", "worked_hours"
                )),
            )
            self.assertEqual(
                [row["start_date"] for row in absences[employee.pk]],
                list(get_employee_absences_for_period(employee, *period).values_list(
                    "start_date", flat=True
                )),
            )
        self.assertEqual(len(segments[self.employee.pk]), 2)

    def test_employment_overlap_decides_membership(self):
        self.employee.termination_date = date(2024, 1, 10)
        self.employee.is_active = False
        self.employee.save()
        self.other.hire_date = date(2024, 1, 29)
        self.other.save()
        self.assertEqual(
            [row["employee"].pk for row in self.matrix()["rows"]], [self.employee.pk]
        )
        self.start, self.end = date(2024, 1, 11), date(2024, 1, 31)
        self.assertEqual(
            [row["employee"].pk for row in self.matrix()["rows"]], [self.other.pk]
        )

    def test_query_count_does_not_grow_with_employees(self):
        self.approved_summary()
        with CaptureQueriesContext(connection) as small:
            services.summarize_teams(self.matrix())
        for index in range(5):
            employee = create_employee(
                user=User.objects.create_user(email=f"extra{index}@example.com"),
                employee_no=f"X{index}", department=self.department, team=self.team,
                position=self.employee.position, hire_date=date(2024, 1, 1),
            )
            self.attendance(2, employee=employee)
            self.absence(10, employee=employee)
            self.calculate(employee)
        with CaptureQueriesContext(connection) as large:
            services.summarize_teams(self.matrix())
        self.assertEqual(len(small), len(large))


class TabelMatrixTests(ReportFixtures, APITestCase):
    def test_month_end_night_shift_is_split_between_periods(self):
        create_calendar_day(date=date(2024, 2, 1), day_type=CalendarDay.DayType.HOLIDAY)
        self.attendance(31, night=True)
        self.end = date(2024, 1, 31)
        january = self.row()
        self.assertEqual(
            self.cell(january, date(2024, 1, 31))["actual"],
            dict(total=D("4.00"), day=D("0.00"), evening=D("2.00"),
                 night=D("2.00"), holiday=D("0.00")),
        )
        self.assertEqual(january["totals"]["actual"]["total"], D("4.00"))
        self.start, self.end = date(2024, 2, 1), date(2024, 2, 29)
        february = self.row()
        self.assertEqual(
            self.cell(february, date(2024, 2, 1))["actual"],
            dict(total=D("7.00"), day=D("2.00"), evening=D("0.00"),
                 night=D("5.00"), holiday=D("7.00")),
        )
        self.assertEqual(february["totals"]["actual"]["total"], D("7.00"))

    def test_all_absence_codes_and_counts(self):
        expected = ["ot", "r", "bl", "u", "pr", "a"]
        for day, kind in enumerate(AbsenceRecord.AbsenceType, 2):
            self.absence(day, kind=kind)
        self.absence(9, 10)
        self.absence(11, status=AbsenceRecord.Status.PENDING)
        self.absence(12, status=AbsenceRecord.Status.REJECTED)
        summary = self.calculate()
        row = self.row()
        codes = [cell["absence_code"] for cell in row["cells"]]
        self.assertEqual(codes[1:7], expected)
        self.assertEqual(codes[8:12], ["ot", "ot", None, None])
        self.assertEqual(
            row["totals"]["absences"], {"ot": 3, "r": 1, "bl": 1, "u": 1, "pr": 1, "a": 1}
        )
        self.assertEqual(row["totals"]["absences"]["ot"], summary.vacation_days)
        self.assertEqual(row["totals"]["rest_days"], summary.rest_days)
        self.assertEqual(row["totals"]["work_period_days"], 28)
        self.assertFalse(row["is_stale"])

    def test_display_hours_switch_only_after_approval(self):
        summary = self.excess_summary()
        day = date(2024, 1, 8)

        def assert_display(status, adjustment_status, source, hours, total):
            row = self.row()
            cell = self.cell(row, day)
            self.assertEqual(
                (row["status"], row["adjustment_status"], row["display_source"]),
                (status, adjustment_status, source),
            )
            self.assertEqual(cell["actual"]["total"], D("11.50"))
            self.assertEqual(cell["adjusted"]["total"], D("6.50"))
            self.assertEqual(cell["display_hours"], D(hours))
            self.assertEqual(row["totals"]["display"]["total"], D(total))
            self.assertFalse(row["is_stale"])

        assert_display("CALCULATED", "DRAFT", "actual", "11.50", "46.00")
        work_hours_services.apply_norm_adjustment(
            summary.norm_adjustment, applied_by=self.admin
        )
        assert_display("CALCULATED", "APPLIED", "actual", "11.50", "46.00")
        summary = work_hours_services.approve_employee_work_hours(
            summary, approved_by=self.admin
        )
        assert_display("APPROVED", "APPLIED", "adjusted", "6.50", "26.00")
        work_hours_services.lock_employee_work_hours(summary, locked_by=self.admin)
        assert_display("LOCKED", "APPLIED", "adjusted", "6.50", "26.00")

    def test_approved_under_norm_displays_actual(self):
        self.norm(hours="100.00")
        self.attendance(1)
        work_hours_services.approve_employee_work_hours(
            self.calculate(), approved_by=self.admin
        )
        row = self.row()
        self.assertEqual((row["status"], row["display_source"]), ("APPROVED", "actual"))
        self.assertTrue(row["under_norm"])
        self.assertEqual(row["totals"]["deficit_hours"], D("88.50"))
        self.assertEqual(row["totals"]["adjusted"], row["totals"]["actual"])

    def test_draft_and_missing_summaries_are_not_reported_as_zero(self):
        self.attendance(1)
        work_hours_services.create_employee_work_hours(
            employee=self.employee, period_start=self.start, period_end=self.end
        )
        for employee, status in ((self.employee, "DRAFT"), (self.other, None)):
            row = self.row(employee)
            self.assertEqual((row["status"], row["is_calculated"]), (status, False))
            self.assertIsNone(row["totals"]["effective_norm_hours"])
            self.assertIsNone(row["totals"]["rest_days"])
        self.assertEqual(self.row()["totals"]["display"]["total"], D("11.50"))

    def test_holiday_hours_are_protected(self):
        self.norm(hours="10.00")
        self.holiday(1)
        self.attendance(1)
        self.attendance(8)
        self.attendance(15, night=True)
        summary = self.calculate()
        work_hours_services.apply_norm_adjustment(
            summary.norm_adjustment, applied_by=self.admin
        )
        work_hours_services.approve_employee_work_hours(summary, approved_by=self.admin)
        matrix = self.matrix()
        row = self.row()
        holiday = self.cell(row, self.start)
        self.assertEqual(holiday["adjusted"], holiday["actual"])
        self.assertEqual(holiday["display_hours"], D("11.50"))
        self.assertEqual(row["totals"]["display"]["holiday"], D("11.50"))
        self.assertTrue(row["night_deducted"])
        summary.refresh_from_db()
        for part in PARTS:
            self.assertEqual(
                row["totals"]["adjusted"][part], getattr(summary, f"adjusted_{part}_hours")
            )
        self.assert_reconciles(matrix)

    def test_hundredths_do_not_drift(self):
        self.norm(hours="20.02")
        for day in (1, 8, 15):
            shift = self.attendance(day, status=AttendanceRecord.Status.DRAFT)
            update_attendance(
                shift, check_out=datetime(2024, 1, day, 17, 20, tzinfo=TZ),
                status=AttendanceRecord.Status.APPROVED,
            )
        self.attendance(10, employee=self.other)
        summary = self.calculate()
        self.calculate(self.other)
        matrix = self.matrix()
        self.assert_reconciles(matrix)
        row = self.row()
        self.assertEqual(row["totals"]["actual"]["total"], D("26.49"))
        self.assertEqual(row["totals"]["adjusted"]["total"], D("20.02"))
        self.assertEqual(summary.excess_hours, D("6.47"))
        self.assertFalse(row["is_stale"])
        overall = services.summarize_departments(matrix)["overall"]["totals"]
        self.assertEqual(overall["actual"]["total"], D("37.99"))
        for value in overall["actual"].values():
            self.assertEqual(value.as_tuple().exponent, -2)

    def test_changes_after_approval_are_flagged_as_stale(self):
        self.approved_summary()
        original = AttendanceRecord.objects.get(work_date=date(2024, 1, 8))
        correction = correct_attendance(
            original, check_out=datetime(2024, 1, 8, 12, tzinfo=TZ)
        )
        self.assertFalse(self.row()["is_stale"])
        update_attendance(correction, status=AttendanceRecord.Status.APPROVED)
        matrix = self.matrix()
        row = self.row()
        self.assertTrue(row["is_stale"])
        cell = self.cell(row, date(2024, 1, 8))
        self.assertEqual(cell["actual"]["total"], D("3.50"))
        self.assertEqual(cell["adjusted"]["total"], D("0.00"))
        self.assert_reconciles(matrix)


class SummaryTests(ReportFixtures, APITestCase):
    def test_groups_reconcile_with_employee_rows(self):
        teamless = create_employee(
            user=User.objects.create_user(email="teamless@example.com"),
            employee_no="E3", department=self.department,
            position=self.employee.position, hire_date=date(2024, 1, 1),
        )
        self.approved_summary()
        self.attendance(9, employee=self.other, night=True)
        self.absence(16, 17, employee=self.other)
        self.calculate(self.other)
        self.attendance(5, employee=teamless)
        matrix = self.matrix()
        departments = services.summarize_departments(matrix)
        teams = services.summarize_teams(matrix)
        self.assertEqual(
            [(item["department"].pk, item["employee_count"], item["calculated_count"])
             for item in departments["results"]],
            [(self.other_department.pk, 1, 1), (self.department.pk, 2, 1)],
        )
        self.assertEqual(
            [item["team"] for item in teams["results"]], [None, self.team, None]
        )
        rows = matrix["rows"]
        for summary in (departments, teams):
            overall = summary["overall"]
            self.assertEqual(overall["employee_count"], 3)
            groups = [item["totals"] for item in summary["results"]]
            for view in ("actual", "adjusted", "display"):
                for part in PARTS:
                    total = overall["totals"][view][part]
                    self.assertEqual(sum(g[view][part] for g in groups), total)
                    self.assertEqual(sum(r["totals"][view][part] for r in rows), total)
            for field in services.SUMMARY_FIELDS:
                known = [r["totals"][field] for r in rows if r["is_calculated"]]
                self.assertEqual(overall["totals"][field], sum(known))
            self.assertEqual(overall["totals"]["absences"]["ot"], 2)
        # 26.00 approved + 11.00 night + 11.50 uncalculated day shift.
        self.assertEqual(departments["overall"]["totals"]["display"]["total"], D("48.50"))


class ExporterTests(ReportFixtures, APITestCase):
    def setUp(self):
        super().setUp()
        self.user.first_name, self.user.last_name = "Oʻgʻiloy", "Gʻaniyeva"
        self.user.save()
        self.other_user.first_name, self.other_user.last_name = "Юлия", "Щербакова"
        self.other_user.save()
        self.department.name = "Ишлаб чиқариш бўлими"
        self.department.save()

    def load(self, content):
        return load_workbook(BytesIO(content))

    def table(self, sheet):
        """Rows keyed by (group header, column header), read back from the file."""
        headers, group = [], None
        for upper, lower in zip(sheet[6], sheet[7]):
            group = upper.value or group
            headers.append((group, lower.value))
        return [
            dict(zip(headers, (cell.value for cell in cells)))
            for cells in sheet.iter_rows(min_row=8)
        ]

    def test_workbook_contents_and_totals(self):
        self.approved_summary()
        self.absence(2, kind=AbsenceRecord.AbsenceType.SICK_LEAVE)
        self.attendance(8, employee=self.other)
        book = self.load(export_tabel_workbook(self.matrix(), department=self.department))
        self.assertEqual(book.sheetnames, ["Tabel", "Boʻlimlar", "Jamoalar"])
        sheet = book["Tabel"]
        self.assertIn("ТАБЕЛЬ УЧЁТА", sheet["A1"].value)
        self.assertEqual(sheet["A2"].value, "Davr: 01.01.2024 – 28.01.2024")
        self.assertIn("Ишлаб чиқариш бўлими", sheet["A3"].value)

        other, worker, totals = self.table(sheet)
        name = ("F.I.Sh. / Ф.И.О.", None)
        self.assertEqual((other[name], worker[name]), ("Юлия Щербакова", "Oʻgʻiloy Gʻaniyeva"))
        self.assertEqual((worker[("01.01", "Du")], worker[("02.01", "Se")]), (6.5, "bl"))
        self.assertIsNone(worker[("03.01", "Ch")])
        self.assertEqual(totals[("08.01", "Du")], 18)
        self.assertEqual(worker[("Tabel", "Jami")], 26)
        self.assertEqual(worker[("Haqiqiy soatlar", "Jami")], 46)
        self.assertEqual(worker[("Moslashtirilgan soatlar", "Jami")], 26)
        self.assertEqual(worker[("Norma", "Amaldagi")], 26)
        self.assertEqual(worker[("Kelmagan kunlar", "bl")], 1)
        self.assertEqual(worker[("Holati", None)], "Tasdiqlangan (eskirgan)")
        self.assertIsNone(other[("Norma", "Amaldagi")])
        self.assertEqual(other[("Holati", None)], "Hisoblanmagan")
        self.assertEqual(totals[("№", None)], "JAMI")
        self.assertEqual(totals[("Tabel", "Jami")], 37.5)

        for title in ("Boʻlimlar", "Jamoalar"):
            *groups, overall = self.table(book[title])
            self.assertEqual(len(groups), 2)
            for key in (("Tabel", "Jami"), ("Haqiqiy soatlar", "Jami")):
                self.assertEqual(overall[key], totals[key])
                self.assertEqual(sum(group[key] for group in groups), totals[key])

    def test_print_setup_and_formats(self):
        self.attendance(1)
        book = self.load(export_tabel_workbook(self.matrix()))
        for sheet in book:
            self.assertEqual(sheet.page_setup.orientation, "landscape")
            self.assertEqual(int(sheet.page_setup.paperSize), 9)
            self.assertEqual(sheet.print_title_rows, "$6:$7")
        sheet = book["Tabel"]
        self.assertEqual(sheet.freeze_panes, "D8")
        self.assertEqual(sheet.print_title_cols, "$A:$C")
        self.assertEqual([item.id for item in sheet.col_breaks.brk], [6 + 28])
        worked = sheet["G9"]
        self.assertEqual((worked.value, worked.number_format), (11.5, "0.00"))
        self.assertEqual(worked.border.left.style, "thin")

    def test_output_is_deterministic(self):
        self.attendance(1)
        matrix = self.matrix()
        self.assertEqual(export_tabel_workbook(matrix), export_tabel_workbook(matrix))

    def test_user_text_is_never_a_formula(self):
        self.user.first_name, self.user.last_name = "=1+1", "\x07Bell"
        self.user.save()
        sheet = self.load(export_tabel_workbook(self.matrix()))["Tabel"]
        self.assertEqual((sheet["C9"].value, sheet["C9"].data_type), ("=1+1 Bell", "s"))

    def test_empty_report_is_a_valid_workbook(self):
        book = self.load(
            export_tabel_workbook(self.matrix(department=create_department(name="X", code="X")))
        )
        (totals,) = self.table(book["Tabel"])
        self.assertEqual(totals[("Tabel", "Jami")], 0)


class ReportAPITests(ReportFixtures, APITestCase):
    def setUp(self):
        super().setUp()
        self.attendance(1)
        self.attendance(1, employee=self.other)

    def get(self, name, user=None, args=None, headers=None, **params):
        self.client.force_authenticate(user or self.manager)
        query = {"period_start": self.start.isoformat(), "period_end": self.end.isoformat()}
        return self.client.get(
            reverse(f"report-{name}", args=args), query | params, headers=headers
        )

    def test_tabel_is_paginated_and_scoped_by_role(self):
        for user, expected in (
            (self.admin, [self.other.pk, self.employee.pk]),
            (self.manager, [self.other.pk, self.employee.pk]),
            (self.user, [self.employee.pk]),
        ):
            data = self.get("tabel", user).data
            self.assertEqual(data["count"], len(expected))
            self.assertEqual([row["employee"]["id"] for row in data["results"]], expected)
            self.assertEqual(len(data["days"]), 28)
        cell = data["results"][0]["cells"][0]
        self.assertEqual(cell["display_hours"], "11.50")
        self.assertEqual(cell["actual"]["day"], "11.50")
        self.assertEqual(cell["adjusted"]["total"], "11.50")
        self.assertEqual(self.get("tabel", page=2).status_code, 404)

    def test_user_without_profile_sees_nothing(self):
        user = User.objects.create_user(email="noprofile@example.com")
        self.assertEqual(self.get("tabel", user).data["results"], [])

    def test_filters(self):
        for params, expected in (
            ({"department": self.department.pk}, [self.employee.pk]),
            ({"department": self.other_department.pk}, [self.other.pk]),
            ({"team": self.team.pk}, [self.employee.pk]),
            ({"employee": self.other.pk}, [self.other.pk]),
            ({"employee": self.other.pk, "team": self.team.pk}, []),
            ({"department": ""}, [self.other.pk, self.employee.pk]),
        ):
            with self.subTest(params=params):
                data = self.get("tabel", **params).data
                self.assertEqual([r["employee"]["id"] for r in data["results"]], expected)
        self.assertEqual(
            self.get("tabel", self.user, employee=self.other.pk).data["results"], []
        )

    def test_invalid_queries_return_field_errors(self):
        for params, field in (
            ({"period_start": ""}, "period_start"),
            ({"period_end": "2024-13-01"}, "period_end"),
            ({"period_end": "2023-12-31"}, "period_end"),
            ({"period_end": "2025-01-01"}, "period_end"),
            ({"department": "999999"}, "department"),
            ({"team": "abc"}, "team"),
        ):
            for name in ("tabel", "departments", "teams", "export"):
                with self.subTest(name=name, params=params):
                    response = self.get(name, **params)
                    self.assertEqual(response.status_code, 400)
                    self.assertEqual(list(response.data), [field])
        self.assertEqual(self.client.get(reverse("report-tabel")).status_code, 400)

    def test_employee_report(self):
        data = self.get("employee", self.user, args=[self.employee.pk]).data
        self.assertEqual(data["report"]["employee"]["employee_no"], "E1")
        self.assertEqual(data["report"]["totals"]["actual"]["total"], "11.50")
        self.assertIsNone(data["report"]["totals"]["effective_norm_hours"])
        self.assertEqual(self.get("employee", args=[self.other.pk]).status_code, 200)
        self.assertEqual(
            self.get("employee", self.user, args=[self.other.pk]).status_code, 404
        )

    def test_summaries_require_manager_role(self):
        for name in ("departments", "teams"):
            self.assertEqual(self.get(name, self.user).status_code, 403)
            for user in (self.admin, self.manager):
                data = self.get(name, user).data
                self.assertEqual(len(data["results"]), 2)
                self.assertEqual(data["overall"]["totals"]["actual"]["total"], "23.00")
        create_team(name="Empty", department=self.department)
        self.assertEqual(len(self.get("teams").data["results"]), 2)

    def test_totals_above_model_precision_are_serialized(self):
        self.norm(hours="9999.99")
        self.calculate()
        self.calculate(self.other)
        data = self.get("departments").data
        self.assertEqual(data["overall"]["totals"]["effective_norm_hours"], "19999.98")

    def test_authentication_and_read_only(self):
        self.client.force_authenticate(None)
        for name in ("tabel", "departments", "teams", "export"):
            self.assertEqual(self.client.get(reverse(f"report-{name}")).status_code, 401)
        self.client.force_authenticate(self.admin)
        self.assertEqual(self.client.post(reverse("report-tabel"), {}).status_code, 405)

    def test_excel_download(self):
        for accept in (None, XLSX_CONTENT_TYPE):
            response = self.get("export", headers={"accept": accept} if accept else None)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response["Content-Type"], XLSX_CONTENT_TYPE)
            self.assertEqual(
                response["Content-Disposition"],
                'attachment; filename="tabel_2024-01-01_2024-01-28.xlsx"',
            )
        book = load_workbook(BytesIO(response.content))
        self.assertEqual(book["Tabel"]["G10"].value, 23)
        self.assertEqual(self.get(
            "export", headers={"accept": XLSX_CONTENT_TYPE}, period_end="bad"
        )["Content-Type"], "application/json")

    def test_employee_download_contains_only_own_data(self):
        response = self.get("export", self.user)
        book = load_workbook(BytesIO(response.content))
        self.assertEqual(book.sheetnames, ["Tabel"])
        self.assertEqual([book["Tabel"].cell(row, 2).value for row in (8, 9)], ["E1", None])
