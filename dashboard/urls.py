from django.urls import path

from .views import (
    DashboardStatsAPIView,
    DashboardOverviewAPIView,
    PlansAndUsageAPIView,
    ContactInquiryAPIView,
)

app_name = "dashboard"

urlpatterns = [
    path("stats/", DashboardStatsAPIView.as_view(), name="dashboard_stats"),
    path("overview/", DashboardOverviewAPIView.as_view(), name="dashboard_overview"),
    path("plans/", PlansAndUsageAPIView.as_view(), name="plans_and_usage"),
    path("contact/", ContactInquiryAPIView.as_view(), name="contact_inquiry"),
]

