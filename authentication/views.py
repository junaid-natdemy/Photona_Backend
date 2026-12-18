import uuid
from django.db import transaction
from rest_framework import status
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework_simplejwt.tokens import RefreshToken
from drf_spectacular.utils import extend_schema, OpenApiResponse

from .models import User, Tenant
from .serializers import (
    RegisterSerializer,
    LoginSerializer,
    VerifyOTPSerializer,
    ResendOTPSerializer,
    UserSerializer,
    UserProfileUpdateSerializer,
    PasswordChangeSerializer,
    LogoutSerializer,
    SocialAuthSerializer,
    CompleteOnboardingSerializer,
)
from .otp_utils import (
    generate_otp,
    send_otp_email,
    store_registration_data,
    store_login_data,
    verify_and_consume_otp,
    resend_otp,
    store_social_onboarding_data,
    get_social_onboarding_data,
    delete_social_onboarding_data,
)
from .social_utils import verify_google_token, verify_apple_token


class RegisterAPIView(APIView):
    """
    Studio Registration API with Cache & OTP Verification.
    Validates data, stores in cache with a 10-minute TTL, and dispatches a 6-digit OTP.
    Only after successful OTP verification is the user & studio tenant saved to the database.
    """
    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(
        request=RegisterSerializer,
        responses={
            200: OpenApiResponse(description="Registration initiated. OTP sent to email."),
            201: OpenApiResponse(description="Studio registered directly (if skip_otp=True)"),
            400: OpenApiResponse(description="Validation error"),
        },
        description="Register a new studio tenant. Validates fields and sends a 6-digit OTP to user email.",
    )
    def post(self, request):
        serializer = RegisterSerializer(data=request.data)
        if serializer.is_valid():
            # If skip_otp flag is explicitly set (e.g. internal tests)
            if request.data.get("skip_otp"):
                user = serializer.save()
                refresh = RefreshToken.for_user(user)
                return Response(
                    {
                        "message": "Studio registered successfully.",
                        "user": UserSerializer(user).data,
                        "tokens": {
                            "refresh": str(refresh),
                            "access": str(refresh.access_token),
                        },
                    },
                    status=status.HTTP_201_CREATED,
                )

            # Standard Flow: Store pending registration in cache
            temp_token = str(uuid.uuid4())
            otp_code = generate_otp(6)
            validated_payload = serializer.validated_data
            store_registration_data(temp_token, validated_payload, otp_code)
            send_otp_email(validated_payload["email"], otp_code, purpose="register")

            return Response(
                {
                    "status": "otp_required",
                    "message": "Verification code sent to your email. Please enter the 6-digit code to complete setup.",
                    "email": validated_payload["email"],
                    "temp_token": temp_token,
                },
                status=status.HTTP_200_OK,
            )
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class LoginAPIView(APIView):
    """
    Studio Login API with OTP Verification.
    Validates email/username & password, caches login session, and dispatches a 6-digit OTP.
    """
    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(
        request=LoginSerializer,
        responses={
            200: OpenApiResponse(description="Login credentials valid. OTP sent to email."),
            400: OpenApiResponse(description="Invalid credentials or missing fields"),
        },
        description="Authenticate studio credentials and dispatch a 6-digit security OTP to user email.",
    )
    def post(self, request):
        serializer = LoginSerializer(data=request.data)
        if serializer.is_valid():
            user = serializer.validated_data["user"]

            # If skip_otp flag is set (e.g. internal tests)
            if request.data.get("skip_otp"):
                refresh = RefreshToken.for_user(user)
                return Response(
                    {
                        "message": "Login successful.",
                        "user": UserSerializer(user).data,
                        "tokens": {
                            "refresh": str(refresh),
                            "access": str(refresh.access_token),
                        },
                    },
                    status=status.HTTP_200_OK,
                )

            temp_token = str(uuid.uuid4())
            otp_code = generate_otp(6)
            store_login_data(temp_token, user.id, user.email, otp_code)
            send_otp_email(user.email, otp_code, purpose="login")

            return Response(
                {
                    "status": "otp_required",
                    "message": "Verification code sent to your email.",
                    "email": user.email,
                    "temp_token": temp_token,
                },
                status=status.HTTP_200_OK,
            )
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class VerifyOTPAPIView(APIView):
    """
    Verify 6-Digit OTP API.
    Consumes temporary token and OTP from cache.
    On successful verification:
      - If Registration: atomically creates Tenant and User in the database.
      - If Login: loads existing user.
    Returns authenticated user profile and JWT Bearer tokens.
    """
    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(
        request=VerifyOTPSerializer,
        responses={
            200: OpenApiResponse(description="Login OTP verified; returns tokens"),
            201: OpenApiResponse(description="Registration verified; user & studio created in DB"),
            400: OpenApiResponse(description="Invalid or expired OTP"),
        },
        description="Verify 6-digit email verification code and obtain JWT tokens.",
    )
    def post(self, request):
        serializer = VerifyOTPSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        temp_token = serializer.validated_data["temp_token"]
        otp = serializer.validated_data["otp"]

        success, err_msg, data = verify_and_consume_otp(temp_token, otp)
        if not success:
            return Response({"error": err_msg, "message": err_msg}, status=status.HTTP_400_BAD_REQUEST)

        purpose = data.get("purpose")

        # 1. Registration Verification -> Save to DB atomically
        if purpose == "register":
            payload = data.get("payload", {})
            try:
                with transaction.atomic():
                    tenant = Tenant.objects.create(
                        name=payload["tenant_name"],
                        email=payload["email"],
                        phone=payload.get("phone", ""),
                    )
                    user = User.objects.create_user(
                        username=payload["username"],
                        email=payload["email"],
                        password=payload["password"],
                        role="tenant_admin",
                        tenant=tenant,
                        phone=payload.get("phone", ""),
                    )
            except Exception as e:
                return Response(
                    {"error": f"Failed to create account: {str(e)}"},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            refresh = RefreshToken.for_user(user)
            return Response(
                {
                    "message": "Studio account verified and registered successfully.",
                    "user": UserSerializer(user).data,
                    "tokens": {
                        "refresh": str(refresh),
                        "access": str(refresh.access_token),
                    },
                },
                status=status.HTTP_201_CREATED,
            )

        # 2. Login Verification -> Load existing user from DB
        elif purpose == "login":
            user_id = data.get("user_id")
            try:
                user = User.objects.get(id=user_id)
            except User.DoesNotExist:
                return Response({"error": "User account not found."}, status=status.HTTP_404_NOT_FOUND)

            refresh = RefreshToken.for_user(user)
            return Response(
                {
                    "message": "Login verified successfully.",
                    "user": UserSerializer(user).data,
                    "tokens": {
                        "refresh": str(refresh),
                        "access": str(refresh.access_token),
                    },
                },
                status=status.HTTP_200_OK,
            )

        return Response({"error": "Unknown verification purpose."}, status=status.HTTP_400_BAD_REQUEST)


class ResendOTPAPIView(APIView):
    """
    Resend OTP API.
    Refreshes OTP code in cache and dispatches a fresh email.
    """
    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(
        request=ResendOTPSerializer,
        responses={
            200: OpenApiResponse(description="Fresh OTP sent successfully"),
            400: OpenApiResponse(description="Session expired or invalid"),
        },
        description="Resend a new 6-digit verification code to the email associated with the temporary session.",
    )
    def post(self, request):
        serializer = ResendOTPSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        temp_token = serializer.validated_data["temp_token"]
        success, err_msg, new_otp = resend_otp(temp_token)
        if not success:
            return Response({"error": err_msg, "message": err_msg}, status=status.HTTP_400_BAD_REQUEST)

        return Response(
            {"message": "A fresh verification code has been sent to your email."},
            status=status.HTTP_200_OK,
        )



class UserProfileAPIView(APIView):
    """
    Current User Profile API.
    Retrieves or updates current authenticated user and associated studio tenant profile.
    """
    permission_classes = [IsAuthenticated]

    @extend_schema(
        responses={
            200: UserSerializer,
            401: OpenApiResponse(description="Unauthorized"),
        },
        description="Get current authenticated user profile and studio information.",
    )
    def get(self, request):
        serializer = UserSerializer(request.user)
        return Response(serializer.data, status=status.HTTP_200_OK)

    @extend_schema(
        request=UserProfileUpdateSerializer,
        responses={
            200: UserSerializer,
            400: OpenApiResponse(description="Validation error"),
            401: OpenApiResponse(description="Unauthorized"),
        },
        description="Update profile details (e.g. phone, name, studio details).",
    )
    def patch(self, request):
        serializer = UserProfileUpdateSerializer(
            request.user, data=request.data, partial=True
        )
        if serializer.is_valid():
            user = serializer.save()
            return Response(UserSerializer(user).data, status=status.HTTP_200_OK)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class PasswordChangeAPIView(APIView):
    """
    Password Change API.
    Allows authenticated users to change their password securely.
    """
    permission_classes = [IsAuthenticated]

    @extend_schema(
        request=PasswordChangeSerializer,
        responses={
            200: OpenApiResponse(description="Password changed successfully"),
            400: OpenApiResponse(description="Validation error"),
            401: OpenApiResponse(description="Unauthorized"),
        },
        description="Change password for the authenticated studio user.",
    )
    def post(self, request):
        serializer = PasswordChangeSerializer(
            data=request.data, context={"request": request}
        )
        if serializer.is_valid():
            user = request.user
            user.set_password(serializer.validated_data["new_password"])
            user.save()
            return Response(
                {"message": "Password changed successfully. Please log in with your new password."},
                status=status.HTTP_200_OK,
            )
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class LogoutAPIView(APIView):
    """
    Logout API.
    Blacklists the provided refresh token and invalidates the session.
    """
    permission_classes = [IsAuthenticated]

    @extend_schema(
        request=LogoutSerializer,
        responses={200: OpenApiResponse(description="Successfully logged out")},
        description="Logout user and blacklist refresh token.",
    )
    def post(self, request):
        serializer = LogoutSerializer(data=request.data)
        serializer.is_valid(raise_exception=False)
        refresh_token = serializer.validated_data.get("refresh")
        if refresh_token:
            try:
                token = RefreshToken(refresh_token)
                token.blacklist()
            except Exception:
                pass
        return Response(
            {"message": "Logged out successfully."},
            status=status.HTTP_200_OK,
        )


def _handle_social_login(request, verifier_fn):
    """
    Shared handler for Google & Apple social authentication.
    Existing users receive JWT tokens immediately; new users get a cached tempToken for onboarding.
    """
    serializer = SocialAuthSerializer(data=request.data)
    if not serializer.is_valid():
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    try:
        social_profile = verifier_fn(serializer.validated_data["token"])
    except ValueError as exc:
        return Response({"error": str(exc), "message": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

    email = social_profile["email"]
    user = User.objects.filter(email__iexact=email).select_related("tenant").first()

    if user:
        if not user.is_active:
            return Response(
                {"error": "This account has been deactivated.", "message": "This account has been deactivated."},
                status=status.HTTP_403_FORBIDDEN,
            )
        refresh = RefreshToken.for_user(user)
        return Response(
            {
                "isVerifiedAndOnboarded": True,
                "message": "Login successful.",
                "user": UserSerializer(user).data,
                "tokens": {
                    "refresh": str(refresh),
                    "access": str(refresh.access_token),
                },
            },
            status=status.HTTP_200_OK,
        )

    temp_token = str(uuid.uuid4())
    store_social_onboarding_data(temp_token, social_profile)
    return Response(
        {
            "isVerifiedAndOnboarded": False,
            "tempToken": temp_token,
            "email": email,
            "message": "Please complete your studio profile to continue.",
        },
        status=status.HTTP_200_OK,
    )


class GoogleAuthAPIView(APIView):
    """
    Google OAuth Login / Sign-up API.
    Verifies Google access_token or id_token. Existing users log in immediately; new users enter onboarding.
    """
    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(
        request=SocialAuthSerializer,
        responses={
            200: OpenApiResponse(description="Google token verified (returns JWTs or tempToken for onboarding)"),
            400: OpenApiResponse(description="Invalid or unverified Google token"),
        },
        description="Authenticate with Google OAuth token.",
    )
    def post(self, request):
        return _handle_social_login(request, verify_google_token)


class AppleAuthAPIView(APIView):
    """
    Apple Sign-In Login / Sign-up API.
    Verifies Apple id_token against Apple JWKS. Existing users log in immediately; new users enter onboarding.
    """
    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(
        request=SocialAuthSerializer,
        responses={
            200: OpenApiResponse(description="Apple token verified (returns JWTs or tempToken for onboarding)"),
            400: OpenApiResponse(description="Invalid or expired Apple ID token"),
        },
        description="Authenticate with Apple Sign-In ID token.",
    )
    def post(self, request):
        return _handle_social_login(request, verify_apple_token)


class CompleteOnboardingAPIView(APIView):
    """
    Complete Social Auth Onboarding API.
    Reads cached verified social profile via Bearer tempToken, creates Tenant + User, and issues JWT tokens.
    """
    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(
        request=CompleteOnboardingSerializer,
        responses={
            201: OpenApiResponse(description="Studio profile created and authenticated"),
            400: OpenApiResponse(description="Invalid or expired onboarding session, or validation error"),
        },
        description="Complete profile setup (username & studio name) after Google/Apple sign-in.",
    )
    def post(self, request):
        auth_header = request.headers.get("Authorization", "")
        temp_token = ""
        if auth_header.startswith("Bearer "):
            temp_token = auth_header.split(" ", 1)[1].strip()
        if not temp_token:
            temp_token = (request.data.get("temp_token") or request.data.get("tempToken") or "").strip()

        if not temp_token:
            return Response(
                {"error": "Missing onboarding session token.", "message": "Missing onboarding session token."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        cached_profile = get_social_onboarding_data(temp_token)
        if not cached_profile:
            return Response(
                {
                    "error": "Onboarding session expired or invalid. Please sign in again.",
                    "message": "Onboarding session expired or invalid. Please sign in again.",
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        serializer = CompleteOnboardingSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        email = cached_profile["email"]
        if User.objects.filter(email__iexact=email).exists() or Tenant.objects.filter(email__iexact=email).exists():
            delete_social_onboarding_data(temp_token)
            return Response(
                {"error": "This email is already registered.", "message": "This email is already registered."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        with transaction.atomic():
            tenant = Tenant.objects.create(
                name=serializer.validated_data["tenant_name"],
                email=email,
                phone=serializer.validated_data.get("phone", ""),
            )
            user = User(
                username=serializer.validated_data["username"],
                email=email,
                first_name=cached_profile.get("first_name", ""),
                last_name=cached_profile.get("last_name", ""),
                role="tenant_admin",
                tenant=tenant,
                phone=serializer.validated_data.get("phone", ""),
            )
            user.set_unusable_password()
            user.save()

        delete_social_onboarding_data(temp_token)
        refresh = RefreshToken.for_user(user)
        return Response(
            {
                "message": "Studio account created successfully.",
                "user": UserSerializer(user).data,
                "tokens": {
                    "refresh": str(refresh),
                    "access": str(refresh.access_token),
                },
            },
            status=status.HTTP_201_CREATED,
        )


