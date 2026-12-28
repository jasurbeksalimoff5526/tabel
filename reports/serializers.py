from rest_framework import serializers

from departments.models import Department
from employees.models import Employee
from schedules.models import CalendarDay
from teams.models import Team


MAX_PERIOD_DAYS = 92


class ReportPeriodSerializer(serializers.Serializer):
    period_start = serializers.DateField()
    period_end = serializers.DateField()

    def validate(self, attrs):
        if attrs["period_end"] < attrs["period_start"]:
            raise serializers.ValidationError(
                {"period_end": ["Period end cannot be earlier than period start."]}
            )
        if (attrs["period_end"] - attrs["period_start"]).days >= MAX_PERIOD_DAYS:
            raise serializers.ValidationError(
                {"period_end": [f"Period cannot exceed {MAX_PERIOD_DAYS} days."]}
            )
        return attrs


class ReportQuerySerializer(ReportPeriodSerializer):
    department = serializers.PrimaryKeyRelatedField(
        queryset=Department.objects.all(), required=False, allow_null=True
    )
    team = serializers.PrimaryKeyRelatedField(
        queryset=Team.objects.all(), required=False, allow_null=True
    )
    employee = serializers.PrimaryKeyRelatedField(
        queryset=Employee.objects.all(), required=False, allow_null=True
    )


class ReportHoursField(serializers.DecimalField):
    def __init__(self, **kwargs):
        # Wider than the 6-digit model columns: aggregates span many employees.
        super().__init__(max_digits=12, decimal_places=2, read_only=True, **kwargs)


class ReportHoursSerializer(serializers.Serializer):
    total = ReportHoursField()
    day = ReportHoursField()
    evening = ReportHoursField()
    night = ReportHoursField()
    holiday = ReportHoursField()


class ReportDaySerializer(serializers.Serializer):
    date = serializers.DateField()
    day_type = serializers.ChoiceField(choices=CalendarDay.DayType.choices)


class NamedObjectSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()


class ReportEmployeeSerializer(serializers.ModelSerializer):
    full_name = serializers.SerializerMethodField()
    department = NamedObjectSerializer()
    team = NamedObjectSerializer(allow_null=True)
    position = NamedObjectSerializer()

    class Meta:
        model = Employee
        fields = (
            "id", "employee_no", "full_name", "department", "team", "position",
            "work_regime", "hire_date", "termination_date",
        )
        read_only_fields = fields

    def get_full_name(self, obj) -> str:
        return obj.user.get_full_name() or obj.user.email


class TabelCellSerializer(serializers.Serializer):
    date = serializers.DateField()
    is_employed = serializers.BooleanField()
    absence_code = serializers.CharField(allow_null=True)
    actual = ReportHoursSerializer()
    adjusted = ReportHoursSerializer()
    display_hours = ReportHoursField()


class ReportTotalsSerializer(serializers.Serializer):
    individual_norm_hours = ReportHoursField(allow_null=True)
    effective_norm_hours = ReportHoursField(allow_null=True)
    actual = ReportHoursSerializer()
    adjusted = ReportHoursSerializer()
    display = ReportHoursSerializer()
    deficit_hours = ReportHoursField(allow_null=True)
    excess_hours = ReportHoursField(allow_null=True)
    unabsorbed_excess_hours = ReportHoursField(allow_null=True)
    work_period_days = serializers.IntegerField(allow_null=True)
    rest_days = serializers.IntegerField(allow_null=True)
    absences = serializers.DictField(child=serializers.IntegerField())


class TabelRowSerializer(serializers.Serializer):
    employee = ReportEmployeeSerializer()
    work_hours = serializers.IntegerField(allow_null=True)
    # Plain strings: more choice fields would rename existing OpenAPI enums.
    status = serializers.CharField(allow_null=True)
    adjustment_status = serializers.CharField(allow_null=True)
    display_source = serializers.ChoiceField(choices=("actual", "adjusted"))
    is_calculated = serializers.BooleanField()
    is_stale = serializers.BooleanField()
    under_norm = serializers.BooleanField(allow_null=True)
    night_deducted = serializers.BooleanField(allow_null=True)
    cells = TabelCellSerializer(many=True)
    totals = ReportTotalsSerializer()


class TabelMatrixSerializer(ReportPeriodSerializer):
    """One page of the tabel, in the project's standard pagination envelope."""

    count = serializers.IntegerField()
    next = serializers.URLField(allow_null=True)
    previous = serializers.URLField(allow_null=True)
    days = ReportDaySerializer(many=True)
    results = TabelRowSerializer(many=True)


class EmployeeReportSerializer(ReportPeriodSerializer):
    days = ReportDaySerializer(many=True)
    report = TabelRowSerializer()


class AggregateSerializer(serializers.Serializer):
    employee_count = serializers.IntegerField()
    calculated_count = serializers.IntegerField()
    stale_count = serializers.IntegerField()
    totals = ReportTotalsSerializer()


class DepartmentAggregateSerializer(AggregateSerializer):
    department = NamedObjectSerializer()


class TeamAggregateSerializer(DepartmentAggregateSerializer):
    team = NamedObjectSerializer(allow_null=True)


class DepartmentSummarySerializer(ReportPeriodSerializer):
    results = DepartmentAggregateSerializer(many=True)
    overall = AggregateSerializer()


class TeamSummarySerializer(ReportPeriodSerializer):
    results = TeamAggregateSerializer(many=True)
    overall = AggregateSerializer()
