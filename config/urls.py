from django.contrib import admin
from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/v1/", include("accounts.urls")),
    path("api/v1/", include("departments.urls")),
    path("api/v1/", include("teams.urls")),
    path("api/v1/", include("employees.urls")),
    path("api/v1/", include("shifts.urls")),
    path("api/v1/", include("schedules.urls")),
    path("api/v1/", include("attendance.urls")),
    path("api/v1/", include("work_hours.urls")),
    path("api/v1/", include("reports.urls")),
    path("api/schema/", SpectacularAPIView.as_view(), name="schema"),
    path(
        "api/docs/",
        SpectacularSwaggerView.as_view(url_name="schema"),
        name="swagger-ui",
    ),
]
