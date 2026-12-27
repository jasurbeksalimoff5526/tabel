from rest_framework.routers import DefaultRouter

from .views import EmployeeWorkHoursViewSet, NormAdjustmentViewSet, NormPeriodViewSet

router = DefaultRouter()
router.register("norm-periods", NormPeriodViewSet, basename="norm-period")
router.register("work-hours", EmployeeWorkHoursViewSet, basename="work-hours")
router.register("norm-adjustments", NormAdjustmentViewSet, basename="norm-adjustment")

urlpatterns = router.urls
