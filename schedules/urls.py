from rest_framework.routers import DefaultRouter

from .views import CalendarDayViewSet, ShiftAssignmentViewSet

router = DefaultRouter()
router.register("calendar-days", CalendarDayViewSet, basename="calendar-day")
router.register("schedules", ShiftAssignmentViewSet, basename="schedule")

urlpatterns = router.urls
