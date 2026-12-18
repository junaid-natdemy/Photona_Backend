import uuid
from django.db import models
from django.utils import timezone
from events.models import Event


class EventShareLink(models.Model):
    """
    Shareable guest link for an event with optional PIN code and expiration.
    """
    event = models.ForeignKey(
        Event,
        on_delete=models.CASCADE,
        related_name="share_links",
    )
    token = models.UUIDField(
        default=uuid.uuid4,
        unique=True,
        editable=False,
    )
    label = models.CharField(
        max_length=255,
        default="Guest Portal Link",
        help_text="Studio-visible label for this share link.",
    )
    is_all_photos_accessible = models.BooleanField(
        default=True,
        help_text="If True, guests can view all photos. If False, guests must use selfie search.",
    )
    allow_upload = models.BooleanField(
        default=True,
        help_text="Allow guests to upload a selfie photo from gallery.",
    )
    allow_back_camera = models.BooleanField(
        default=True,
        help_text="Allow guests to switch to rear camera during selfie search.",
    )
    pin_code = models.CharField(
        max_length=32,
        blank=True,
        null=True,
        help_text="Optional PIN code required for guests to access.",
    )
    expires_at = models.DateTimeField(
        blank=True,
        null=True,
        help_text="Optional expiration date and time.",
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Link for {self.event.name} ({self.token})"

    @property
    def is_expired(self):
        if self.expires_at and timezone.now() > self.expires_at:
            return True
        return False

    @property
    def has_pin(self):
        return bool(self.pin_code)


class GuestLead(models.Model):
    """
    Lead captured when a guest performs an AI selfie search on a shared portal
    (matching Photona-Trail/gallery/models.py::GuestLead).
    """
    event = models.ForeignKey(
        Event,
        on_delete=models.CASCADE,
        related_name="leads",
    )
    share_link = models.ForeignKey(
        EventShareLink,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="leads",
    )
    name = models.CharField(max_length=255)
    age = models.PositiveIntegerField(null=True, blank=True)
    phone = models.CharField(max_length=50)
    email = models.EmailField(blank=True, null=True)
    selfie = models.ImageField(upload_to="leads/selfies/", null=True, blank=True)
    matched_count = models.PositiveIntegerField(default=0)
    whatsapp_sent = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.name} ({self.phone}) - {self.event.name}"
