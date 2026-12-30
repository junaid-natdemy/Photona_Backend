import json
import uuid
from django.db.models import Count, Sum
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated, AllowAny
from drf_spectacular.utils import extend_schema, OpenApiResponse

from events.models import Event, EventPhoto
from events.serializers import EventListSerializer
from .models import ContactInquiry, PaymentTransaction, SubscriptionPlan
from .billing_service import (
    activate_studio_subscription,
    get_or_create_studio_subscription,
    get_tenant_usage,
)
from .razorpay_provider import (
    cancel_razorpay_subscription,
    create_razorpay_order,
    create_razorpay_subscription,
    fetch_razorpay_payment_method,
    verify_razorpay_payment_signature,
    verify_razorpay_subscription_signature,
    verify_razorpay_webhook_signature,
)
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
        if not tenant:
            return Response({"detail": "No studio tenant assigned."}, status=status.HTTP_400_BAD_REQUEST)

        sub = get_or_create_studio_subscription(tenant)
        usage = get_tenant_usage(tenant)
        active_events = tenant.events.filter(is_active=True).count()
        plan = sub.plan

        storage_limit_mb = sub.effective_storage_limit_mb
        album_limit = sub.effective_album_limit
        storage_pct = (
            min(100, int((usage["storage_used_mb"] / storage_limit_mb) * 100))
            if storage_limit_mb > 0
            else 0
        )
        event_pct = (
            min(100, int((usage["events_count"] / album_limit) * 100))
            if album_limit > 0
            else 0
        )

        available_plans = []
        for p in SubscriptionPlan.objects.filter(is_active=True).order_by("sort_order", "id"):
            available_plans.append(
                {
                    "id": p.id,
                    "slug": p.slug,
                    "name": p.name,
                    "description": p.description,
                    "price_monthly": float(p.price_monthly),
                    "price_yearly": float(p.price_yearly),
                    "currency": p.currency,
                    "storage_limit_mb": p.storage_limit_mb,
                    "album_limit": p.album_limit,
                    "trial_days": p.trial_days,
                    "is_popular": p.is_popular,
                    "features": {
                        "allow_watermark": p.allow_watermark,
                        "allow_whatsapp": p.allow_whatsapp,
                        "allow_presets": p.allow_presets,
                        "allow_custom_templates": p.allow_custom_templates,
                        "allow_pin_protection": p.allow_pin_protection,
                        "allow_gdrive_import": p.allow_gdrive_import,
                    },
                }
            )

        invoices = []
        for tx in PaymentTransaction.objects.filter(tenant=tenant).select_related("plan").order_by("-created_at")[:25]:
            invoices.append(
                {
                    "id": tx.invoice_number,
                    "date": tx.created_at.strftime("%d %b %Y"),
                    "item": f"{tx.plan.name if tx.plan else 'Plan'} ({tx.billing_cycle.title()})",
                    "amount": f"₹{float(tx.amount):,.0f}",
                    "amount_raw": float(tx.amount),
                    "method": tx.method or tx.gateway.title(),
                    "status": tx.status.title(),
                }
            )

        renewal_dt = sub.current_period_end if sub.is_paid else sub.trial_expire_date
        current_tier = {
            "id": plan.id,
            "slug": plan.slug,
            "name": plan.name,
            "status": sub.status,
            "is_active_access": sub.is_active_access,
            "is_paid": sub.is_paid,
            "trial_days_remaining": sub.trial_days_remaining,
            "badge": "Active Paid" if sub.is_paid else f"7-Day Trial ({sub.trial_days_remaining or 0}d left)",
            "billing_cycle": sub.billing_cycle,
            "price": float(sub.subscribed_price),
            "renewal_date": renewal_dt.strftime("%d %b %Y") if renewal_dt else None,
            "payment_method": sub.payment_method_label or None,
            "updated_source": sub.updated_source,
            "has_autopay": bool(
                sub.razorpay_subscription_id
                and sub.updated_source == "user"
                and sub.status != "cancelled"
            ),
            "storage_limit_mb": storage_limit_mb,
            "album_limit": album_limit,
            "features": {
                "allow_watermark": plan.allow_watermark,
                "allow_whatsapp": plan.allow_whatsapp,
                "allow_presets": plan.allow_presets,
                "allow_custom_templates": plan.allow_custom_templates,
                "allow_pin_protection": plan.allow_pin_protection,
                "allow_gdrive_import": plan.allow_gdrive_import,
            },
        }

        usages = {
            "total_events": usage["events_count"],
            "active_events": active_events,
            "event_usage_pct": event_pct,
            "total_photos": usage["photos_count"],
            "storage_used_bytes": usage["storage_used_bytes"],
            "storage_used_mb": usage["storage_used_mb"],
            "storage_usage_pct": storage_pct,
        }

        return Response(
            {
                "current_tier": current_tier,
                "usages": usages,
                "plans": available_plans,
                "recent_invoices": invoices,
            },
            status=status.HTTP_200_OK,
        )


class BillingCheckoutAPIView(APIView):
    """
    Create a Razorpay order for upgrading/switching a studio's subscription plan.
    """
    permission_classes = [IsAuthenticated]

    def post(self, request):
        tenant = getattr(request.user, "tenant", None)
        if not tenant:
            return Response({"detail": "No studio tenant assigned."}, status=status.HTTP_400_BAD_REQUEST)

        plan_id = request.data.get("plan_id")
        billing_cycle = (request.data.get("billing_cycle") or "monthly").strip().lower()
        if billing_cycle not in ("monthly", "yearly"):
            return Response({"detail": "billing_cycle must be 'monthly' or 'yearly'."}, status=status.HTTP_400_BAD_REQUEST)

        plan = get_object_or_404(SubscriptionPlan, pk=plan_id, is_active=True)
        amount = float(plan.price_yearly if billing_cycle == "yearly" else plan.price_monthly)
        if amount <= 0:
            return Response({"detail": "Free plan does not require checkout."}, status=status.HTTP_400_BAD_REQUEST)

        try:
            order = create_razorpay_subscription(
                plan=plan,
                billing_cycle=billing_cycle,
                notes={"tenant_id": str(tenant.id), "plan_id": str(plan.id), "billing_cycle": billing_cycle},
            )
        except Exception as exc:
            return Response(
                {"detail": f"Razorpay subscription checkout failed: {exc}"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response(
            {
                "order": order,
                "plan": {"id": plan.id, "name": plan.name, "slug": plan.slug, "billing_cycle": billing_cycle},
                "prefill": {"name": tenant.name, "email": tenant.email, "contact": tenant.phone or ""},
            },
            status=status.HTTP_200_OK,
        )


class BillingVerifyAPIView(APIView):
    """
    Verify Razorpay payment signature, record PaymentTransaction, and activate StudioSubscription.
    """
    permission_classes = [IsAuthenticated]

    def post(self, request):
        tenant = getattr(request.user, "tenant", None)
        if not tenant:
            return Response({"detail": "No studio tenant assigned."}, status=status.HTTP_400_BAD_REQUEST)

        plan_id = request.data.get("plan_id")
        billing_cycle = (request.data.get("billing_cycle") or "monthly").strip().lower()
        order_id = (request.data.get("razorpay_order_id") or "").strip()
        subscription_id = (request.data.get("razorpay_subscription_id") or "").strip()
        payment_id = (request.data.get("razorpay_payment_id") or f"pay_sim_{uuid.uuid4().hex[:12]}").strip()
        signature = (request.data.get("razorpay_signature") or "").strip()

        if not plan_id or (not order_id and not subscription_id):
            return Response(
                {"detail": "plan_id and razorpay_subscription_id (or razorpay_order_id) are required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if subscription_id:
            if not verify_razorpay_subscription_signature(subscription_id, payment_id, signature):
                return Response({"detail": "Invalid Razorpay subscription signature."}, status=status.HTTP_400_BAD_REQUEST)
        elif not verify_razorpay_payment_signature(order_id, payment_id, signature):
            return Response({"detail": "Invalid Razorpay payment signature."}, status=status.HTTP_400_BAD_REQUEST)

        plan = get_object_or_404(SubscriptionPlan, pk=plan_id, is_active=True)
        amount = plan.price_yearly if billing_cycle == "yearly" else plan.price_monthly
        method_label = fetch_razorpay_payment_method(payment_id)

        sub = activate_studio_subscription(
            tenant=tenant,
            plan=plan,
            billing_cycle=billing_cycle,
            source="user",
            actor=request.user,
            subscribed_price=amount,
            razorpay_subscription_id=subscription_id,
            payment_method_label=method_label,
        )

        invoice_num = f"INV-{timezone.now().strftime('%Y%m%d')}-{uuid.uuid4().hex[:6].upper()}"
        tx = PaymentTransaction.objects.create(
            invoice_number=invoice_num,
            tenant=tenant,
            subscription=sub,
            plan=plan,
            amount=amount,
            currency=plan.currency,
            billing_cycle=billing_cycle,
            gateway="razorpay",
            method=method_label,
            status="paid",
            razorpay_payment_id=payment_id,
            razorpay_order_id=order_id,
            razorpay_signature=signature,
            recorded_by=request.user,
        )

        return Response(
            {
                "status": "activated",
                "invoice_number": tx.invoice_number,
                "plan": plan.name,
                "billing_cycle": billing_cycle,
                "method": method_label,
            },
            status=status.HTTP_200_OK,
        )


class BillingCancelAPIView(APIView):
    """
    Allow studio owner to cancel auto-renewal (retaining existing data without deletion).
    """
    permission_classes = [IsAuthenticated]

    def post(self, request):
        tenant = getattr(request.user, "tenant", None)
        if not tenant:
            return Response({"detail": "No studio tenant assigned."}, status=status.HTTP_400_BAD_REQUEST)

        sub = get_or_create_studio_subscription(tenant)
        autopay_cancelled = False
        if sub.razorpay_subscription_id:
            try:
                cancel_razorpay_subscription(sub.razorpay_subscription_id, cancel_at_cycle_end=True)
                autopay_cancelled = True
            except Exception:
                # Proceed with local cancellation if gateway subscription is already cancelled/inactive
                pass

        sub.status = "cancelled"
        sub.updated_source = "user"
        sub.updated_by = request.user
        sub.save(update_fields=["status", "updated_source", "updated_by", "updated_at"])
        return Response(
            {
                "status": "cancelled",
                "autopay_cancelled": autopay_cancelled,
                "message": "Auto-renewal cancelled. Your plan remains active until the end of your current billing period.",
            },
            status=status.HTTP_200_OK,
        )


class RazorpayWebhookAPIView(APIView):
    """
    Razorpay Webhook endpoint (HMAC-SHA256 verified) for payment.captured / subscription.charged.
    """
    permission_classes = [AllowAny]

    def post(self, request):
        signature = request.headers.get("X-Razorpay-Signature", "")
        if not verify_razorpay_webhook_signature(request.body, signature):
            return Response({"detail": "Invalid webhook signature."}, status=status.HTTP_400_BAD_REQUEST)

        try:
            payload = json.loads(request.body.decode("utf-8"))
        except Exception:
            return Response({"detail": "Invalid JSON."}, status=status.HTTP_400_BAD_REQUEST)

        event_type = payload.get("event", "")
        payment_entity = ((payload.get("payload") or {}).get("payment") or {}).get("entity") or {}
        subscription_entity = ((payload.get("payload") or {}).get("subscription") or {}).get("entity") or {}
        notes = payment_entity.get("notes") or subscription_entity.get("notes") or {}

        if event_type in ("payment.captured", "subscription.charged"):
            tenant_id = notes.get("tenant_id")
            plan_id = notes.get("plan_id")
            cycle = notes.get("billing_cycle") or "monthly"
            if tenant_id and plan_id:
                from authentication.models import Tenant
                tenant = Tenant.objects.filter(pk=tenant_id).first()
                plan = SubscriptionPlan.objects.filter(pk=plan_id).first()
                if tenant and plan:
                    rzp_pay_id = payment_entity.get("id", "")
                    if not PaymentTransaction.objects.filter(razorpay_payment_id=rzp_pay_id).exists():
                        amount = float(payment_entity.get("amount", 0)) / 100.0
                        method_label = (payment_entity.get("method") or "Razorpay").title()
                        sub = activate_studio_subscription(
                            tenant=tenant,
                            plan=plan,
                            billing_cycle=cycle,
                            source="user",
                            subscribed_price=amount,
                            razorpay_subscription_id=subscription_entity.get("id", ""),
                            payment_method_label=method_label,
                        )
                        PaymentTransaction.objects.create(
                            invoice_number=f"INV-{timezone.now().strftime('%Y%m%d')}-{uuid.uuid4().hex[:6].upper()}",
                            tenant=tenant,
                            subscription=sub,
                            plan=plan,
                            amount=amount,
                            currency=payment_entity.get("currency", "INR"),
                            billing_cycle=cycle,
                            gateway="razorpay",
                            method=method_label,
                            status="paid",
                            razorpay_payment_id=rzp_pay_id,
                            razorpay_order_id=payment_entity.get("order_id", ""),
                        )
        elif event_type in ("subscription.cancelled", "subscription.halted", "subscription.completed"):
            rzp_sub_id = subscription_entity.get("id", "")
            if rzp_sub_id:
                sub = StudioSubscription.objects.filter(razorpay_subscription_id=rzp_sub_id).first()
                if sub:
                    sub.status = "cancelled" if event_type == "subscription.cancelled" else "expired"
                    sub.updated_source = "system"
                    sub.save(update_fields=["status", "updated_source", "updated_at"])

        return Response({"received": True}, status=status.HTTP_200_OK)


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

