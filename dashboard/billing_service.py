from datetime import timedelta
from decimal import Decimal
from django.db.models import Sum, Value
from django.db.models.functions import Coalesce
from django.utils import timezone

from events.models import Event, EventPhoto
from .models import StudioSubscription, SubscriptionPlan


FEATURE_LABELS = {
    "allow_watermark": "Custom Watermark",
    "allow_whatsapp": "WhatsApp Auto-Link Send",
    "allow_presets": "Image Compression & Presets",
    "allow_custom_templates": "Custom Portal Templates",
    "allow_pin_protection": "PIN Protection",
    "allow_gdrive_import": "Google Drive Import",
}


def get_default_free_plan() -> SubscriptionPlan:
    plan = SubscriptionPlan.objects.filter(slug="free").first()
    if plan:
        return plan
    return SubscriptionPlan.objects.create(
        slug="free",
        name="Free (7-Day Trial)",
        description="7-day full-feature trial",
        price_monthly=0,
        price_yearly=0,
        storage_limit_mb=5 * 1024,
        album_limit=5,
        trial_days=7,
        allow_watermark=True,
        allow_whatsapp=True,
        allow_presets=True,
        allow_custom_templates=True,
        allow_pin_protection=True,
        allow_gdrive_import=True,
        sort_order=1,
    )


def get_or_create_studio_subscription(tenant) -> StudioSubscription:
    sub = (
        StudioSubscription.objects.select_related("plan", "updated_by")
        .filter(tenant=tenant)
        .first()
    )
    if sub:
        return sub

    free_plan = get_default_free_plan()
    return StudioSubscription.objects.create(
        tenant=tenant,
        plan=free_plan,
        status="trial",
        billing_cycle="trial",
        subscribed_price=Decimal("0.00"),
        trial_start_date=getattr(tenant, "created_at", None) or timezone.now(),
        trial_duration_days=free_plan.trial_days or 7,
        is_paid=False,
        updated_source="system",
    )


def get_tenant_usage(tenant) -> dict:
    events_count = Event.objects.filter(tenant=tenant).count()
    agg = EventPhoto.objects.filter(event__tenant=tenant).aggregate(
        storage_used_bytes=Coalesce(Sum("file_size"), Value(0)),
    )
    storage_used_bytes = int(agg["storage_used_bytes"] or 0)
    photos_count = EventPhoto.objects.filter(event__tenant=tenant).count()
    return {
        "events_count": events_count,
        "photos_count": photos_count,
        "storage_used_bytes": storage_used_bytes,
        "storage_used_mb": round(storage_used_bytes / (1024 * 1024), 2),
    }


def check_can_create_event(tenant) -> tuple[bool, str | None]:
    sub = get_or_create_studio_subscription(tenant)
    if not sub.is_active_access:
        return False, "Your trial or subscription has expired. Please upgrade your plan to create new events."

    limit = sub.effective_album_limit
    if limit > 0:
        current = Event.objects.filter(tenant=tenant).count()
        if current >= limit:
            return (
                False,
                f"Event limit reached ({current}/{limit} on {sub.plan.name}). Delete an old event or upgrade your plan.",
            )
    return True, None


def check_can_upload_photos(tenant, incoming_bytes: int = 0) -> tuple[bool, str | None]:
    sub = get_or_create_studio_subscription(tenant)
    if not sub.is_active_access:
        return False, "Your trial or subscription has expired. Please upgrade your plan to upload photos."

    limit_mb = sub.effective_storage_limit_mb
    if limit_mb > 0:
        limit_bytes = limit_mb * 1024 * 1024
        usage = get_tenant_usage(tenant)
        used_bytes = usage["storage_used_bytes"]
        if used_bytes + max(0, int(incoming_bytes)) > limit_bytes:
            used_gb = round(used_bytes / (1024 * 1024 * 1024), 2)
            limit_gb = round(limit_mb / 1024, 2)
            return (
                False,
                f"Storage limit reached ({used_gb} GB / {limit_gb} GB on {sub.plan.name}). Delete old photos or upgrade your plan.",
            )
    return True, None


def check_feature_allowed(tenant, feature_key: str) -> tuple[bool, str | None]:
    sub = get_or_create_studio_subscription(tenant)
    if not sub.is_active_access:
        return False, "Your trial or subscription has expired. Please upgrade your plan."

    allowed = bool(getattr(sub.plan, feature_key, True))
    if not allowed:
        label = FEATURE_LABELS.get(feature_key, feature_key)
        return False, f"{label} is not included in the {sub.plan.name} plan. Upgrade to Pro or Business to unlock."
    return True, None


def activate_studio_subscription(
    tenant,
    plan: SubscriptionPlan,
    billing_cycle: str = "monthly",
    source: str = "user",
    actor=None,
    subscribed_price=None,
    period_days: int | None = None,
    admin_note: str = "",
    razorpay_subscription_id: str = "",
    payment_method_label: str = "",
) -> StudioSubscription:
    """
    Shared activation function called by both Razorpay checkout/webhook and Super Admin manual approval.
    """
    sub = get_or_create_studio_subscription(tenant)
    now = timezone.now()

    if billing_cycle == "trial" or plan.slug == "free":
        sub.plan = plan
        sub.status = "trial"
        sub.billing_cycle = "trial"
        sub.subscribed_price = Decimal("0.00")
        sub.is_paid = False
        sub.trial_start_date = now
        sub.trial_duration_days = plan.trial_days or 7
        sub.current_period_start = None
        sub.current_period_end = None
    else:
        if period_days is None:
            period_days = 365 if billing_cycle == "yearly" else 30
        if subscribed_price is None:
            subscribed_price = plan.price_yearly if billing_cycle == "yearly" else plan.price_monthly
        sub.plan = plan
        sub.status = "active"
        sub.billing_cycle = billing_cycle
        sub.subscribed_price = Decimal(str(subscribed_price))
        sub.is_paid = True
        sub.current_period_start = now
        sub.current_period_end = now + timedelta(days=period_days)

    sub.updated_source = source
    sub.updated_by = actor
    if admin_note:
        sub.admin_note = admin_note[:255]
    if razorpay_subscription_id:
        sub.razorpay_subscription_id = razorpay_subscription_id
    if payment_method_label:
        sub.payment_method_label = payment_method_label

    sub.save()
    return sub
