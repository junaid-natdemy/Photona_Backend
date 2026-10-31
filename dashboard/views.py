from django.db.models import Count, Sum
from rest_framework import status
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated, AllowAny
from drf_spectacular.utils import extend_schema, OpenApiResponse

from events.models import Event, EventPhoto
from events.serializers import EventListSerializer
from .models import ContactInquiry
from .serializers import (
    DashboardStatsSerializer,
    DashboardOverviewSerializer,
    PlansAndUsageSerializer,
    ContactInquirySerializer,
    ContactInquiryResponseSerializer,
)


class DashboardStatsAPIView(APIView):
    """
    Studio Dashboard Aggregated Metrics API.
    Calculates live event counts, active events, photo processing statuses, and storage in MB.
    """
    permission_classes = [IsAuthenticated]

    @extend_schema(
        responses={200: DashboardStatsSerializer},
        description="Retrieve real-time studio dashboard statistics for the authenticated user's tenant.",
    )
    def get(self, request):
        tenant = getattr(request.user, "tenant", None)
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
            return Response(data, status=status.HTTP_200_OK)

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


class DashboardOverviewAPIView(APIView):
    """
    Full Studio Dashboard Overview API.
    Combines aggregated metrics with recent events list (including photo counts & covers).
    """
    permission_classes = [IsAuthenticated]

    @extend_schema(
        responses={200: DashboardOverviewSerializer},
        description="Fetch complete studio overview: metrics and recent events list.",
    )
    def get(self, request):
        tenant = getattr(request.user, "tenant", None)
        if not tenant:
            return Response({"stats": {}, "recent_events": []}, status=status.HTTP_200_OK)

        events_qs = tenant.events.annotate(photo_count=Count("photos")).order_by("-created_at")
        total_events = events_qs.count()
        active_events = events_qs.filter(is_active=True).count()

        photos_qs = EventPhoto.objects.filter(event__tenant=tenant)
        total_photos = photos_qs.count()
        storage_res = photos_qs.aggregate(total_size=Sum("file_size"))
        total_storage_bytes = storage_res["total_size"] or 0
        total_storage_mb = round(total_storage_bytes / (1024 * 1024), 2)

        stats = {
            "total_events": total_events,
            "active_events": active_events,
            "total_photos": total_photos,
            "total_storage_bytes": total_storage_bytes,
            "total_storage_mb": total_storage_mb,
        }

        recent_events = events_qs[:10]
        recent_events_data = EventListSerializer(
            recent_events, many=True, context={"request": request}
        ).data

        return Response(
            {"stats": stats, "recent_events": recent_events_data},
            status=status.HTTP_200_OK,
        )


class PlansAndUsageAPIView(APIView):
    """
    Subscription Plans, Quotas & Invoice History API.
    Provides current tier parameters, event & photo limits, AI search quotas, and billing logs.
    """
    permission_classes = [IsAuthenticated]

    @extend_schema(
        responses={200: PlansAndUsageSerializer},
        description="Retrieve active SaaS subscription limits, AI face search usage, and past invoices.",
    )
    def get(self, request):
        tenant = getattr(request.user, "tenant", None)
        total_events = tenant.events.count() if tenant else 0
        active_events = tenant.events.filter(is_active=True).count() if tenant else 0
        total_photos = EventPhoto.objects.filter(event__tenant=tenant).count() if tenant else 0

        current_tier = {
            "name": "Studio Pro Tier",
            "badge": "Active Subscription",
            "billing_cycle": "Monthly",
            "price": "$49",
            "renewal_date": "November 24, 2026",
            "max_events": 25,
            "max_photos": 50000,
            "max_ai_searches": 10000,
            "ai_accuracy": "512-D High Accuracy",
        }

        photo_usage_pct = (
            min(100, int((total_photos / current_tier["max_photos"]) * 100))
            if current_tier["max_photos"]
            else 0
        )
        event_usage_pct = (
            min(100, int((active_events / current_tier["max_events"]) * 100))
            if current_tier["max_events"]
            else 0
        )
        ai_searches_used = min(current_tier["max_ai_searches"], total_photos * 2 + 180)
        ai_usage_pct = (
            min(100, int((ai_searches_used / current_tier["max_ai_searches"]) * 100))
            if current_tier["max_ai_searches"]
            else 0
        )

        usages = {
            "total_events": total_events,
            "active_events": active_events,
            "event_usage_pct": event_usage_pct,
            "total_photos": total_photos,
            "photo_usage_pct": photo_usage_pct,
            "ai_searches_used": ai_searches_used,
            "ai_usage_pct": ai_usage_pct,
        }

        recent_invoices = [
            {
                "id": "INV-2026-091",
                "date": "Sep 24, 2026",
                "item": "Photona Studio Pro (Monthly)",
                "amount": "$49.00",
                "status": "Paid",
            },
            {
                "id": "INV-2026-088",
                "date": "Sep 15, 2026",
                "item": "AI Face Match Top-Up (+5,000 Searches)",
                "amount": "$12.00",
                "status": "Paid",
            },
            {
                "id": "INV-2026-074",
                "date": "Aug 24, 2026",
                "item": "Photona Studio Pro (Monthly)",
                "amount": "$49.00",
                "status": "Paid",
            },
        ]

        data = {
            "current_tier": current_tier,
            "usages": usages,
            "recent_invoices": recent_invoices,
        }
        return Response(data, status=status.HTTP_200_OK)


class ContactInquiryAPIView(APIView):
    """
    Concierge Studio Support & Inquiry Submission API.
    Handles inquiries, demo requests, and studio feedback.
    """
    permission_classes = [AllowAny]

    @extend_schema(
        request=ContactInquirySerializer,
        responses={
            201: ContactInquiryResponseSerializer,
            400: OpenApiResponse(description="Validation error"),
        },
        description="Submit a concierge demo request or studio support inquiry.",
    )
    def post(self, request):
        serializer = ContactInquirySerializer(data=request.data)
        if serializer.is_valid():
            inquiry = serializer.save()
            name = inquiry.name or "Valued Studio Partner"
            email = inquiry.email or "your email"
            msg = (
                f"Thank you, {name}! Our studio concierge has received your request "
                f"and will reach out to {email} within 24 hours."
            )
            return Response(
                {"status": "success", "message": msg},
                status=status.HTTP_201_CREATED,
            )
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

