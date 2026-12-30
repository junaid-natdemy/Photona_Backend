from django.urls import path

from .views import (
    DashboardStatsAPIView,
    DashboardOverviewAPIView,
    PlansAndUsageAPIView,
    ContactInquiryAPIView,
    BillingCheckoutAPIView,
    BillingVerifyAPIView,
    BillingCancelAPIView,
    RazorpayWebhookAPIView,
)

app_name = "dashboard"

urlpatterns = [
    path("stats/", DashboardStatsAPIView.as_view(), name="dashboard_stats"),
    path("overview/", DashboardOverviewAPIView.as_view(), name="dashboard_overview"),
    path("plans/", PlansAndUsageAPIView.as_view(), name="plans_and_usage"),
    path("billing/checkout/", BillingCheckoutAPIView.as_view(), name="billing_checkout"),
    path("billing/verify/", BillingVerifyAPIView.as_view(), name="billing_verify"),
    path("billing/cancel/", BillingCancelAPIView.as_view(), name="billing_cancel"),
    path("billing/webhook/razorpay/", RazorpayWebhookAPIView.as_view(), name="razorpay_webhook"),
    path("contact/", ContactInquiryAPIView.as_view(), name="contact_inquiry"),
]

