from django.urls import path
from rest_framework_simplejwt.views import TokenRefreshView

from .accounts_views import (
    RegisterAPIView,
    LoginAPIView,
    UserProfileAPIView,
    LogoutAPIView,
    DashboardStatsAPIView,
)

urlpatterns = [
    path("register/", RegisterAPIView.as_view(), name="account_register"),
    path("login/", LoginAPIView.as_view(), name="account_login"),
    path("profile/", UserProfileAPIView.as_view(), name="account_profile"),
    path("logout/", LogoutAPIView.as_view(), name="account_logout"),
    path("token/refresh/", TokenRefreshView.as_view(), name="token_refresh"),
    path("dashboard/stats/", DashboardStatsAPIView.as_view(), name="account_dashboard_stats"),
]
