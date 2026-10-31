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
    is_all_photos_accessible = models.BooleanField(
        default=True,
        help_text="If True, guests can view all photos. If False, guests must use selfie search.",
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
