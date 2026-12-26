from rest_framework.routers import DefaultRouter

from .views import ShiftTypeViewSet

router = DefaultRouter()
router.register("shift-types", ShiftTypeViewSet, basename="shift-type")

urlpatterns = router.urls
