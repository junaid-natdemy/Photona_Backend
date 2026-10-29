from django.db.models import Sum
from rest_framework import status
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework_simplejwt.tokens import RefreshToken
from drf_spectacular.utils import extend_schema, OpenApiResponse

from events.models import EventPhoto
from .accounts_serializers import (
    RegisterSerializer,
    LoginSerializer,
    LogoutSerializer,
    UserSerializer,
    DashboardStatsSerializer,
)


class RegisterAPIView(APIView):
    """
    Studio Registration API.
    Converts Photona accounts.views.register_view into a REST API.
    Creates a new Tenant and tenant_admin User atomically, and returns JWT tokens.
    """
    permission_classes = [AllowAny]

    @extend_schema(
        request=RegisterSerializer,
        responses={
            201: OpenApiResponse(description="Studio registered successfully with tokens"),
            400: OpenApiResponse(description="Validation errors"),
        },
        description="Register a new studio tenant and admin user account.",
    )
    def post(self, request):
        serializer = RegisterSerializer(data=request.data)
        if serializer.is_valid():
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
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class LoginAPIView(APIView):
    """
    Studio Login API.
    Converts Photona accounts.views.login_view into a REST API.
    Authenticates username/password and returns JWT access & refresh tokens.
    """
    permission_classes = [AllowAny]

    @extend_schema(
        request=LoginSerializer,
        responses={
            200: OpenApiResponse(description="Login successful with tokens"),
            400: OpenApiResponse(description="Invalid credentials or missing fields"),
        },
        description="Authenticate studio user credentials and obtain JWT tokens.",
    )
    def post(self, request):
        serializer = LoginSerializer(data=request.data)
        if serializer.is_valid():
            user = serializer.validated_data["user"]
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
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class UserProfileAPIView(APIView):
    """
    Current User Profile API.
    Returns the authenticated user details and their associated studio tenant.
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


class LogoutAPIView(APIView):
    """
    Logout API.
    Converts Photona accounts.views.logout_view into a REST API.
    """
    permission_classes = [IsAuthenticated]

    @extend_schema(
        request=LogoutSerializer,
        responses={200: OpenApiResponse(description="Successfully logged out")},
        description="Logout the user and optionally blacklist their refresh token.",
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


class DashboardStatsAPIView(APIView):
    """
    Studio Dashboard Overview & Metrics API.
    Converts Photona accounts.views.dashboard_stats into a REST API.
    Returns aggregated metrics for the current studio tenant:
    - total events and active events
    - total photos, processing photos, and completed photos
    - total storage consumed in bytes and MB
    - tenant profile info
    """
    permission_classes = [IsAuthenticated]

    @extend_schema(
        responses={
            200: DashboardStatsSerializer,
            401: OpenApiResponse(description="Unauthorized"),
        },
        description="Fetch aggregated studio dashboard statistics for the authenticated user.",
    )
    def get(self, request):
        user = request.user
        tenant = getattr(user, "tenant", None)

        if not tenant:
            data = {
                "total_events": 0,
                "active_events": 0,
                "total_photos": 0,
                "processing_photos": 0,
                "completed_photos": 0,
                "total_storage_bytes": 0,
                "total_storage_mb": 0.0,
                "tenant": None,
            }
            serializer = DashboardStatsSerializer(data)
            return Response(serializer.data, status=status.HTTP_200_OK)

        events_qs = tenant.events.all()
        total_events = events_qs.count()
        active_events = events_qs.filter(is_active=True).count()

        photos_qs = EventPhoto.objects.filter(event__tenant=tenant)
        total_photos = photos_qs.count()
        processing_photos = photos_qs.filter(processing_status="processing").count()
        completed_photos = photos_qs.filter(processing_status="completed").count()

        storage_res = photos_qs.aggregate(total_size=Sum("file_size"))
        total_storage_bytes = storage_res["total_size"] or 0
        total_storage_mb = round(total_storage_bytes / (1024 * 1024), 2)

        data = {
            "total_events": total_events,
            "active_events": active_events,
            "total_photos": total_photos,
            "processing_photos": processing_photos,
            "completed_photos": completed_photos,
            "total_storage_bytes": total_storage_bytes,
            "total_storage_mb": total_storage_mb,
            "tenant": tenant,
        }
        serializer = DashboardStatsSerializer(data)
        return Response(serializer.data, status=status.HTTP_200_OK)
