from django.urls import path

from .views import EmailTokenObtainPairView, EmailTokenRefreshView, MeView

app_name = "accounts"

urlpatterns = [
    path("auth/token/", EmailTokenObtainPairView.as_view(), name="token_obtain_pair"),
    path("auth/token/refresh/", EmailTokenRefreshView.as_view(), name="token_refresh"),
    path("auth/me/", MeView.as_view(), name="me"),
]
