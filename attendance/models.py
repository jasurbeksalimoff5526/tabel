from decimal import Decimal

from django.conf import settings
from django.db import models


class AttendanceRecord(models.Model):
    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Draft"
        CONFIRMED = "CONFIRMED", "Confirmed"
        APPROVED = "APPROVED", "Approved"
        LOCKED = "LOCKED", "Locked"

    employee = models.ForeignKey(
        "employees.Employee",
        on_delete=models.PROTECT,
        related_name="attendance_records",
    )
    supersedes = models.OneToOneField(
        "self", on_delete=models.PROTECT, null=True, blank=True,
        related_name="superseded_by",
    )
    shift_assignment = models.ForeignKey(
        "schedules.ShiftAssignment",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="attendance_records",
    )
    shift_type = models.ForeignKey("shifts.ShiftType", on_delete=models.PROTECT)
    work_date = models.DateField()
    check_in = models.DateTimeField()
    check_out = models.DateTimeField(null=True, blank=True)
    break_hours = models.DecimalField(
        max_digits=6,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    worked_hours = models.DecimalField(
        max_digits=6,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    day_hours = models.DecimalField(
        max_digits=6,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    evening_hours = models.DecimalField(
        max_digits=6,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    night_hours = models.DecimalField(
        max_digits=6,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    holiday_hours = models.DecimalField(
        max_digits=6,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    status = models.CharField(
        max_length=10,
        choices=Status.choices,
        default=Status.DRAFT,
    )
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-work_date", "-check_in", "-id"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(check_out__isnull=True)
                | models.Q(check_out__gt=models.F("check_in")),
                name="attendance_checkout_after_checkin",
            ),
            models.CheckConstraint(
                condition=models.Q(break_hours__gte=0)
                & models.Q(worked_hours__gte=0),
                name="attendance_hours_non_negative",
            ),
            models.UniqueConstraint(
                fields=["employee", "work_date", "check_in"],
                condition=models.Q(supersedes__isnull=True),
                name="attendance_employee_date_checkin_unique",
            ),
        ]
        indexes = [
            models.Index(
                fields=["employee", "work_date"],
                name="attendance_employee_date_idx",
            ),
            models.Index(
                fields=["work_date", "status"],
                name="attendance_date_status_idx",
            ),
        ]

    def __str__(self):
        return f"{self.employee_id} {self.work_date} {self.check_in}"


class AttendanceDaySegment(models.Model):
    attendance_record = models.ForeignKey(
        AttendanceRecord,
        on_delete=models.CASCADE,
        related_name="day_segments",
    )
    segment_date = models.DateField()
    worked_hours = models.DecimalField(
        max_digits=6,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    day_hours = models.DecimalField(
        max_digits=6,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    evening_hours = models.DecimalField(
        max_digits=6,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    night_hours = models.DecimalField(
        max_digits=6,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    holiday_hours = models.DecimalField(
        max_digits=6,
        decimal_places=2,
        default=Decimal("0.00"),
    )

    class Meta:
        ordering = ["segment_date", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["attendance_record", "segment_date"],
                name="attendance_record_segment_date_unique",
            ),
        ]
        indexes = [
            models.Index(fields=["segment_date"], name="attendance_segment_date_idx"),
        ]

    def __str__(self):
        return f"{self.attendance_record_id} {self.segment_date}"


class AbsenceRecord(models.Model):
    class AbsenceType(models.TextChoices):
        VACATION = "ot", "Vacation"
        MATERNITY = "r", "Maternity"
        SICK_LEAVE = "bl", "Sick leave"
        OTHER_EXCUSED = "u", "Other excused"
        UNEXCUSED = "pr", "Unexcused"
        ADMIN_LEAVE = "a", "Administrative leave"

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        APPROVED = "APPROVED", "Approved"
        REJECTED = "REJECTED", "Rejected"
        CANCELLED = "CANCELLED", "Cancelled"

    employee = models.ForeignKey(
        "employees.Employee",
        on_delete=models.PROTECT,
        related_name="absence_records",
    )
    absence_type = models.CharField(max_length=2, choices=AbsenceType.choices)
    start_date = models.DateField()
    end_date = models.DateField()
    status = models.CharField(
        max_length=10,
        choices=Status.choices,
        default=Status.PENDING,
    )
    reason = models.TextField(blank=True)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="approved_absence_records",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-start_date", "-id"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(end_date__gte=models.F("start_date")),
                name="absence_end_not_before_start",
            ),
        ]
        indexes = [
            models.Index(
                fields=["employee", "start_date", "end_date"],
                name="absence_employee_dates_idx",
            ),
            models.Index(
                fields=["absence_type", "status"],
                name="absence_type_status_idx",
            ),
        ]

    def __str__(self):
        return f"{self.employee_id} {self.absence_type} {self.start_date}"
