from django.urls import path
from rest_framework_simplejwt.views import TokenRefreshView

from .views import (
    RegisterAPIView,
    LoginAPIView,
    VerifyOTPAPIView,
    ResendOTPAPIView,
    GoogleAuthAPIView,
    AppleAuthAPIView,
    CompleteOnboardingAPIView,
    UserProfileAPIView,
    PasswordChangeAPIView,
    LogoutAPIView,
)

app_name = "authentication"

urlpatterns = [
    path("register/", RegisterAPIView.as_view(), name="register"),
    path("login/", LoginAPIView.as_view(), name="login"),
    path("verify-otp/", VerifyOTPAPIView.as_view(), name="verify_otp"),
    path("resend-otp/", ResendOTPAPIView.as_view(), name="resend_otp"),
    path("google/", GoogleAuthAPIView.as_view(), name="google_auth"),
    path("apple/", AppleAuthAPIView.as_view(), name="apple_auth"),
    path("complete-onboarding/", CompleteOnboardingAPIView.as_view(), name="complete_onboarding"),
    path("profile/", UserProfileAPIView.as_view(), name="profile"),
    path("password/change/", PasswordChangeAPIView.as_view(), name="password_change"),
    path("token/refresh/", TokenRefreshView.as_view(), name="token_refresh"),
    path("logout/", LogoutAPIView.as_view(), name="logout"),
]

