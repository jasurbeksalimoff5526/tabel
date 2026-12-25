from rest_framework.routers import DefaultRouter

from .views import EmployeeViewSet, PositionViewSet

router = DefaultRouter()
router.register("positions", PositionViewSet, basename="position")
router.register("employees", EmployeeViewSet, basename="employee")

urlpatterns = router.urls
