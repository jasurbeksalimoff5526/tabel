from datetime import datetime
from decimal import Decimal
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.pagebreak import Break, ColBreak
from openpyxl.writer.excel import ExcelWriter

from attendance.models import AbsenceRecord
from schedules.models import CalendarDay
from work_hours.models import EmployeeWorkHours

from .services import ABSENCE_CODES, summarize_departments, summarize_teams


XLSX_CONTENT_TYPE = (
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
)
HOURS_FORMAT = "0.00"
COUNT_FORMAT = "0"
# Fixed file metadata keeps the output byte-for-byte reproducible.
FIXED_TIMESTAMP = datetime(2000, 1, 1)

GROUP_ROW = 6
HEADER_ROW = 7
FIRST_DATA_ROW = 8

THIN = Side(style="thin", color="808080")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
CENTER = Alignment(horizontal="center", vertical="center", wrap_text=True)
VERTICAL = Alignment(horizontal="center", vertical="center", text_rotation=90)
LEFT = Alignment(horizontal="left", vertical="center", wrap_text=True)
RIGHT = Alignment(horizontal="right", vertical="center")
PLAIN_FONT = Font(name="Calibri", size=10)
BOLD_FONT = Font(name="Calibri", size=10, bold=True)
TITLE_FONT = Font(name="Calibri", size=14, bold=True)
HEADER_FILL = PatternFill("solid", fgColor="D9E1F2")
REST_FILL = PatternFill("solid", fgColor="EDEDED")
HOLIDAY_FILL = PatternFill("solid", fgColor="F8CBAD")
TOTAL_FILL = PatternFill("solid", fgColor="FFF2CC")
DAY_FILLS = {
    CalendarDay.DayType.SATURDAY: REST_FILL,
    CalendarDay.DayType.SUNDAY: REST_FILL,
    CalendarDay.DayType.HOLIDAY: HOLIDAY_FILL,
}

WEEKDAYS = ("Du", "Se", "Ch", "Pa", "Ju", "Sh", "Ya")
ABSENCE_LEGEND = {
    AbsenceRecord.AbsenceType.VACATION: "ot (от) – mehnat taʼtili",
    AbsenceRecord.AbsenceType.MATERNITY: "r (р) – homiladorlik va tugʻish taʼtili",
    AbsenceRecord.AbsenceType.SICK_LEAVE: "bl (б) – kasallik varaqasi",
    AbsenceRecord.AbsenceType.OTHER_EXCUSED: "u – boshqa sababli",
    AbsenceRecord.AbsenceType.UNEXCUSED: "pr (пр) – sababsiz",
    AbsenceRecord.AbsenceType.ADMIN_LEAVE: "a – maʼmuriy taʼtil",
}
STATUS_LABELS = {
    None: "Hisoblanmagan",
    EmployeeWorkHours.Status.DRAFT: "Hisoblanmagan",
    EmployeeWorkHours.Status.CALCULATED: "Hisoblangan",
    EmployeeWorkHours.Status.APPROVED: "Tasdiqlangan",
    EmployeeWorkHours.Status.LOCKED: "Yopilgan",
}

HOUR_PART_LABELS = (
    ("total", "Jami"),
    ("day", "Kunduzgi"),
    ("evening", "Kechki"),
    ("night", "Tungi"),
    ("holiday", "Bayram"),
)
# (group label, column label, path inside ``totals``, number format)
METRIC_COLUMNS = (
    ("Tabel", "Jami", ("display", "total"), HOURS_FORMAT),
    ("Norma", "Individual", ("individual_norm_hours",), HOURS_FORMAT),
    ("Norma", "Amaldagi", ("effective_norm_hours",), HOURS_FORMAT),
    *(
        ("Haqiqiy soatlar", label, ("actual", part), HOURS_FORMAT)
        for part, label in HOUR_PART_LABELS
    ),
    *(
        ("Moslashtirilgan soatlar", label, ("adjusted", part), HOURS_FORMAT)
        for part, label in HOUR_PART_LABELS
    ),
    ("Farq", "Ortiqcha", ("excess_hours",), HOURS_FORMAT),
    ("Farq", "Yetishmagan", ("deficit_hours",), HOURS_FORMAT),
    ("Farq", "Taqsimlanmagan", ("unabsorbed_excess_hours",), HOURS_FORMAT),
    ("Kunlar", "Ish davri", ("work_period_days",), COUNT_FORMAT),
    ("Kunlar", "Dam olish", ("rest_days",), COUNT_FORMAT),
    *(
        ("Kelmagan kunlar", code, ("absences", code), COUNT_FORMAT)
        for code in ABSENCE_CODES
    ),
)


def _display_text(value):
    if isinstance(value, Decimal):
        return f"{value:.2f}"
    return "" if value is None else str(value)


def _write(ws, row, column, value, *, font=PLAIN_FONT, alignment=LEFT, fill=None,
           number_format=None, border=BORDER):
    cell = ws.cell(row=row, column=column)
    if isinstance(value, str):
        cell.value = ILLEGAL_CHARACTERS_RE.sub("", value)
        # Names come from users: never let "=..." be stored as a formula.
        cell.data_type = "s"
    else:
        cell.value = value
    cell.font = font
    cell.alignment = alignment
    if border is not None:
        cell.border = border
    if fill is not None:
        cell.fill = fill
    if number_format is not None:
        cell.number_format = number_format
    return cell


def _merge(ws, first_row, first_column, last_row, last_column):
    if (first_row, first_column) != (last_row, last_column):
        ws.merge_cells(
            start_row=first_row, start_column=first_column,
            end_row=last_row, end_column=last_column,
        )


def _write_title_block(ws, title, matrix, department, team):
    lines = (
        title,
        f"Davr: {matrix['period_start']:%d.%m.%Y} – {matrix['period_end']:%d.%m.%Y}",
        f"Boʻlim: {department.name if department else 'Barchasi'}",
        f"Jamoa: {team.name if team else 'Barchasi'}",
        "Belgilar: " + "; ".join(ABSENCE_LEGEND[code] for code in ABSENCE_CODES),
    )
    for row, text in enumerate(lines, 1):
        _write(
            ws, row, 1, text, border=None,
            font=TITLE_FONT if row == 1 else PLAIN_FONT,
            alignment=Alignment(vertical="center"),
        )


def _write_identity_headers(ws, labels):
    for column, label in enumerate(labels, 1):
        for row in (GROUP_ROW, HEADER_ROW):
            _write(
                ws, row, column, label if row == GROUP_ROW else None,
                font=BOLD_FONT, alignment=CENTER, fill=HEADER_FILL,
            )
        _merge(ws, GROUP_ROW, column, HEADER_ROW, column)


def _write_metric_headers(ws, first_column):
    group_start = first_column
    for offset, (group, label, _, _) in enumerate(METRIC_COLUMNS):
        column = first_column + offset
        starts_group = offset == 0 or METRIC_COLUMNS[offset - 1][0] != group
        ends_group = (
            offset == len(METRIC_COLUMNS) - 1 or METRIC_COLUMNS[offset + 1][0] != group
        )
        if starts_group:
            group_start = column
        _write(
            ws, GROUP_ROW, column, group if starts_group else None,
            font=BOLD_FONT, alignment=CENTER, fill=HEADER_FILL,
        )
        _write(
            ws, HEADER_ROW, column, label,
            font=BOLD_FONT, alignment=VERTICAL, fill=HEADER_FILL,
        )
        if ends_group:
            _merge(ws, GROUP_ROW, group_start, GROUP_ROW, column)


def _write_metrics(ws, row, first_column, totals, **style):
    for column, (_, _, path, number_format) in enumerate(METRIC_COLUMNS, first_column):
        value = totals
        for key in path:
            value = value[key]
        _write(
            ws, row, column, value,
            alignment=RIGHT, number_format=number_format, **style,
        )


def _write_total_label(ws, row, last_column):
    for column in range(1, last_column + 1):
        _write(
            ws, row, column, "JAMI" if column == 1 else None,
            font=BOLD_FONT, alignment=CENTER, fill=TOTAL_FILL,
        )
    _merge(ws, row, 1, row, last_column)


def _fit_columns(ws, *, minimums, maximum=30):
    """Size each column to its longest data value, wrapping beyond ``maximum``."""
    for column in range(1, ws.max_column + 1):
        longest = max(
            (
                len(_display_text(ws.cell(row=row, column=column).value))
                for row in range(FIRST_DATA_ROW, ws.max_row + 1)
            ),
            default=0,
        )
        width = min(maximum, max(minimums.get(column, 5), longest + 2))
        ws.column_dimensions[get_column_letter(column)].width = width


def _setup_page(ws, *, frozen_columns):
    ws.sheet_view.showGridLines = False
    ws.freeze_panes = f"{get_column_letter(frozen_columns + 1)}{FIRST_DATA_ROW}"
    ws.row_dimensions[GROUP_ROW].height = 30
    ws.row_dimensions[HEADER_ROW].height = 84
    ws.page_setup.orientation = ws.ORIENTATION_LANDSCAPE
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_margins.left = ws.page_margins.right = 0.25
    ws.page_margins.top = ws.page_margins.bottom = 0.4
    ws.page_margins.header = ws.page_margins.footer = 0.2
    ws.print_title_rows = f"{GROUP_ROW}:{HEADER_ROW}"
    ws.print_title_cols = f"A:{get_column_letter(frozen_columns)}"
    ws.oddFooter.right.text = "&P / &N"


def _fit_page_width(ws):
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0


def _split_page_width(ws, *, repeated_columns, last_day_column):
    """Print the days and the totals as two readable pages side by side.

    Excel ignores manual breaks in fit-to-page mode, hence the explicit scale.
    """
    def pixels(first, last):
        return sum(
            ws.column_dimensions[get_column_letter(column)].width * 7 + 5
            for column in range(first, last + 1)
        )

    printable = (11.69 - 0.5) * 96
    widest = max(
        pixels(1, last_day_column),
        pixels(1, repeated_columns) + pixels(last_day_column + 1, ws.max_column),
    )
    ws.page_setup.scale = max(10, min(100, int(printable / widest * 97)))
    ws.col_breaks = ColBreak()
    ws.col_breaks.append(Break(id=last_day_column))


def _cell_value(cell):
    if cell["actual"]["total"] > 0:
        return cell["display_hours"]
    return cell["absence_code"]


def _status_label(row):
    label = STATUS_LABELS[row["status"]]
    return f"{label} (eskirgan)" if row["is_stale"] else label


def _write_tabel_sheet(ws, matrix, overall, department, team):
    _write_title_block(
        ws, "ISH VAQTI TABELI / ТАБЕЛЬ УЧЁТА РАБОЧЕГО ВРЕМЕНИ",
        matrix, department, team,
    )
    identity = ("№", "Tabel raqami", "F.I.Sh. / Ф.И.О.", "Lavozim", "Boʻlim / Jamoa", "Rejim")
    first_day = len(identity) + 1
    first_metric = first_day + len(matrix["days"])
    status_column = first_metric + len(METRIC_COLUMNS)
    _write_identity_headers(ws, identity)
    fills = [DAY_FILLS.get(day["day_type"]) for day in matrix["days"]]
    for column, (day, fill) in enumerate(zip(matrix["days"], fills), first_day):
        style = dict(font=BOLD_FONT, alignment=CENTER, fill=fill or HEADER_FILL)
        _write(ws, GROUP_ROW, column, f"{day['date']:%d.%m}", **style)
        _write(ws, HEADER_ROW, column, WEEKDAYS[day["date"].weekday()], **style)
    _write_metric_headers(ws, first_metric)
    for row in (GROUP_ROW, HEADER_ROW):
        _write(
            ws, row, status_column, "Holati" if row == GROUP_ROW else None,
            font=BOLD_FONT, alignment=CENTER, fill=HEADER_FILL,
        )
    _merge(ws, GROUP_ROW, status_column, HEADER_ROW, status_column)

    for number, item in enumerate(matrix["rows"], 1):
        row = FIRST_DATA_ROW + number - 1
        employee = item["employee"]
        unit = employee.department.name
        if employee.team is not None:
            unit = f"{unit} / {employee.team.name}"
        values = (
            number,
            employee.employee_no,
            employee.user.get_full_name() or employee.user.email,
            employee.position.name,
            unit,
            employee.work_regime,
        )
        for column, value in enumerate(values, 1):
            _write(ws, row, column, value)
        for column, (cell, fill) in enumerate(zip(item["cells"], fills), first_day):
            _write(
                ws, row, column, _cell_value(cell),
                alignment=CENTER, fill=fill, number_format=HOURS_FORMAT,
            )
        _write_metrics(ws, row, first_metric, item["totals"])
        _write(ws, row, status_column, _status_label(item))

    total_row = FIRST_DATA_ROW + len(matrix["rows"])
    total_style = dict(font=BOLD_FONT, fill=TOTAL_FILL)
    _write_total_label(ws, total_row, len(identity))
    for index in range(len(matrix["days"])):
        day_total = sum(
            (item["cells"][index]["display_hours"] for item in matrix["rows"]),
            Decimal("0.00"),
        )
        _write(
            ws, total_row, first_day + index, day_total,
            alignment=CENTER, number_format=HOURS_FORMAT, **total_style,
        )
    _write_metrics(ws, total_row, first_metric, overall["totals"], **total_style)
    _write(ws, total_row, status_column, None, **total_style)

    _fit_columns(
        ws, minimums={2: 8, 3: 18, 4: 10, 5: 12, 6: 6, first_metric: 8}, maximum=20
    )
    _setup_page(ws, frozen_columns=3)
    _split_page_width(ws, repeated_columns=3, last_day_column=first_metric - 1)


def _write_summary_sheet(ws, title, matrix, summary, groups, department, team):
    _write_title_block(ws, title, matrix, department, team)
    labels = ("№", *(label for label, _ in groups), "Xodimlar", "Hisoblangan")
    first_metric = len(labels) + 1
    _write_identity_headers(ws, labels)
    _write_metric_headers(ws, first_metric)
    for number, item in enumerate(summary["results"], 1):
        row = FIRST_DATA_ROW + number - 1
        names = (item[key].name if item[key] else "Jamoasiz" for _, key in groups)
        values = (number, *names, item["employee_count"], item["calculated_count"])
        for column, value in enumerate(values, 1):
            _write(ws, row, column, value)
        _write_metrics(ws, row, first_metric, item["totals"])

    total_row = FIRST_DATA_ROW + len(summary["results"])
    total_style = dict(font=BOLD_FONT, fill=TOTAL_FILL)
    overall = summary["overall"]
    _write_total_label(ws, total_row, len(groups) + 1)
    for column, key in enumerate(("employee_count", "calculated_count"), len(groups) + 2):
        _write(ws, total_row, column, overall[key], **total_style)
    _write_metrics(ws, total_row, first_metric, overall["totals"], **total_style)

    minimums = {column: 16 for column in range(2, len(groups) + 2)}
    minimums |= {first_metric - 2: 10, first_metric - 1: 13, first_metric: 8}
    _fit_columns(ws, minimums=minimums)
    _setup_page(ws, frozen_columns=len(groups) + 1)
    _fit_page_width(ws)


def _to_deterministic_bytes(workbook):
    workbook.properties.creator = "Tabel"
    workbook.properties.created = FIXED_TIMESTAMP
    workbook.properties.modified = FIXED_TIMESTAMP
    # ExcelWriter is used directly because Workbook.save() stamps the current time.
    source = BytesIO()
    ExcelWriter(workbook, ZipFile(source, "w")).save()
    target = BytesIO()
    with ZipFile(source) as entries, ZipFile(target, "w", ZIP_DEFLATED) as archive:
        for name in entries.namelist():
            info = ZipInfo(name, date_time=FIXED_TIMESTAMP.timetuple()[:6])
            info.compress_type = ZIP_DEFLATED
            archive.writestr(info, entries.read(name))
    return target.getvalue()


def export_tabel_workbook(matrix, *, department=None, team=None, include_summaries=True):
    """Build the printable ``.xlsx``: daily tabel plus department/team summaries."""
    departments = summarize_departments(matrix)
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Tabel"
    _write_tabel_sheet(sheet, matrix, departments["overall"], department, team)
    if include_summaries:
        _write_summary_sheet(
            workbook.create_sheet("Boʻlimlar"),
            "BOʻLIMLAR BOʻYICHA JAMLANMA / СВОДКА ПО ОТДЕЛАМ",
            matrix, departments,
            (("Boʻlim", "department"),), department, team,
        )
        _write_summary_sheet(
            workbook.create_sheet("Jamoalar"),
            "JAMOALAR BOʻYICHA JAMLANMA / СВОДКА ПО КОМАНДАМ",
            matrix, summarize_teams(matrix),
            (("Boʻlim", "department"), ("Jamoa", "team")), department, team,
        )
    return _to_deterministic_bytes(workbook)
