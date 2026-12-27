from rest_framework.routers import DefaultRouter

from .views import AbsenceRecordViewSet, AttendanceRecordViewSet

router = DefaultRouter()
router.register("attendance", AttendanceRecordViewSet, basename="attendance")
router.register("absences", AbsenceRecordViewSet, basename="absence")

urlpatterns = router.urls
