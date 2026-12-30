from datetime import timedelta
from django.conf import settings
from django.db import models
from django.utils import timezone
from authentication.models import Tenant


class ContactInquiry(models.Model):
    """
    Inquiries and concierge support requests submitted from landing/studio portal.
    """
    name = models.CharField(max_length=150)
    email = models.EmailField()
    subject = models.CharField(max_length=200, blank=True)
    message = models.TextField()
    is_resolved = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name_plural = "Contact Inquiries"

    def __str__(self):
        return f"Inquiry from {self.name} ({self.email})"


class SubscriptionPlan(models.Model):
    """
    Dynamic subscription plan configurable by Super Admin.
    Compatible with Photona-Trail's SubscriptionPlan (storage_limit_mb, album_limit=0 unlimited, is_active).
    """
    name = models.CharField(max_length=100)
    slug = models.SlugField(max_length=100, unique=True)
    description = models.TextField(blank=True, default="")

    price_monthly = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    price_yearly = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    currency = models.CharField(max_length=10, default="INR")

    storage_limit_mb = models.BigIntegerField(
        default=5120,
        help_text="Storage limit in MB (0 for unlimited)",
    )
    album_limit = models.IntegerField(
        default=5,
        help_text="Max events/albums allowed (0 for unlimited)",
    )
    trial_days = models.IntegerField(
        default=0,
        help_text="Trial duration in days (e.g. 7 for Free Trial)",
    )

    # Dynamic Feature Access Toggles
    allow_watermark = models.BooleanField(default=False)
    allow_whatsapp = models.BooleanField(default=False)
    allow_presets = models.BooleanField(default=False)
    allow_custom_templates = models.BooleanField(default=False)
    allow_pin_protection = models.BooleanField(default=False)
    allow_gdrive_import = models.BooleanField(default=True)

    is_popular = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    sort_order = models.IntegerField(default=0)

    # Payment gateway plan IDs (for recurring Razorpay subscriptions)
    razorpay_monthly_plan_id = models.CharField(max_length=120, blank=True, default="")
    razorpay_yearly_plan_id = models.CharField(max_length=120, blank=True, default="")

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["sort_order", "id"]

    def __str__(self):
        limit_str = f"{self.album_limit} events" if self.album_limit > 0 else "unlimited events"
        return f"{self.name} ({self.storage_limit_mb} MB, {limit_str})"


class StudioSubscription(models.Model):
    """
    Active or historical subscription state for a Studio (Tenant).
    Tracks trial/paid state, grandfathered subscribed_price, custom overrides, and audit trail.
    """
    STATUS_CHOICES = [
        ("trial", "Trial"),
        ("active", "Active"),
        ("expiring", "Expiring"),
        ("expired", "Expired"),
        ("cancelled", "Cancelled"),
    ]
    CYCLE_CHOICES = [
        ("trial", "7-Day Trial"),
        ("monthly", "Monthly"),
        ("yearly", "Yearly"),
        ("custom", "Custom"),
    ]
    SOURCE_CHOICES = [
        ("system", "System"),
        ("user", "User"),
        ("admin", "Admin"),
    ]

    tenant = models.OneToOneField(
        Tenant,
        on_delete=models.CASCADE,
        related_name="subscription",
    )
    plan = models.ForeignKey(
        SubscriptionPlan,
        on_delete=models.PROTECT,
        related_name="subscriptions",
    )
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="trial")
    billing_cycle = models.CharField(max_length=20, choices=CYCLE_CHOICES, default="trial")
    subscribed_price = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0,
        help_text="Grandfathered price locked when studio subscribed.",
    )

    custom_storage_limit_mb = models.BigIntegerField(
        null=True,
        blank=True,
        help_text="Optional Super Admin override for storage limit in MB.",
    )
    custom_album_limit = models.IntegerField(
        null=True,
        blank=True,
        help_text="Optional Super Admin override for max events (0 for unlimited).",
    )

    trial_start_date = models.DateTimeField(default=timezone.now)
    trial_duration_days = models.IntegerField(default=7)
    is_paid = models.BooleanField(default=False)

    current_period_start = models.DateTimeField(null=True, blank=True)
    current_period_end = models.DateTimeField(null=True, blank=True)

    # Audit trail: who updated this subscription (Admin vs User vs System)
    updated_source = models.CharField(max_length=20, choices=SOURCE_CHOICES, default="system")
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="updated_subscriptions",
    )
    admin_note = models.CharField(max_length=255, blank=True, default="")

    # Razorpay billing identifiers
    razorpay_subscription_id = models.CharField(max_length=120, blank=True, default="")
    razorpay_customer_id = models.CharField(max_length=120, blank=True, default="")
    payment_method_label = models.CharField(max_length=100, blank=True, default="")

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]

    def __str__(self):
        return f"{self.tenant.name} — {self.plan.name} ({self.status})"

    @property
    def effective_storage_limit_mb(self) -> int:
        if self.custom_storage_limit_mb is not None:
            return int(self.custom_storage_limit_mb)
        return int(self.plan.storage_limit_mb)

    @property
    def effective_album_limit(self) -> int:
        if self.custom_album_limit is not None:
            return int(self.custom_album_limit)
        return int(self.plan.album_limit)

    @property
    def trial_expire_date(self):
        if not self.trial_start_date:
            return None
        days = self.trial_duration_days if self.trial_duration_days is not None else 7
        return self.trial_start_date + timedelta(days=days)

    @property
    def trial_days_remaining(self):
        if self.is_paid:
            return None
        exp = self.trial_expire_date
        if not exp:
            return None
        diff = exp - timezone.now()
        if diff.total_seconds() <= 0:
            return 0
        return max(0, diff.days + (1 if diff.seconds > 0 else 0))

    @property
    def is_active_access(self) -> bool:
        now = timezone.now()
        if self.status == "expired":
            return False
        if self.status == "cancelled":
            # Paid studios who cancel retain access until their already-paid period ends
            return bool(self.is_paid and self.current_period_end and now < self.current_period_end)
        if self.is_paid:
            if self.current_period_end and now > self.current_period_end:
                return False
            return True
        exp = self.trial_expire_date
        return bool(exp and now < exp)


class PaymentTransaction(models.Model):
    """
    Payment & invoice ledger for Razorpay and Super Admin manual offline payments.
    """
    GATEWAY_CHOICES = [
        ("razorpay", "Razorpay"),
        ("manual", "Manual / Offline"),
    ]
    STATUS_CHOICES = [
        ("paid", "Paid"),
        ("pending", "Pending"),
        ("failed", "Failed"),
        ("refunded", "Refunded"),
    ]

    invoice_number = models.CharField(max_length=64, unique=True)
    tenant = models.ForeignKey(
        Tenant,
        on_delete=models.CASCADE,
        related_name="payments",
    )
    subscription = models.ForeignKey(
        StudioSubscription,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="payments",
    )
    plan = models.ForeignKey(
        SubscriptionPlan,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="payments",
    )
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    currency = models.CharField(max_length=10, default="INR")
    billing_cycle = models.CharField(max_length=20, default="monthly")
    gateway = models.CharField(max_length=20, choices=GATEWAY_CHOICES, default="razorpay")
    method = models.CharField(max_length=50, blank=True, default="")
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="paid")

    razorpay_payment_id = models.CharField(max_length=120, blank=True, default="")
    razorpay_order_id = models.CharField(max_length=120, blank=True, default="")
    razorpay_signature = models.CharField(max_length=255, blank=True, default="")

    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="recorded_payments",
    )
    notes = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.invoice_number} — {self.tenant.name} (₹{self.amount})"
