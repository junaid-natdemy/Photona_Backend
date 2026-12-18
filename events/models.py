import uuid
import hashlib
import io
import os
from PIL import Image, ImageOps
from django.db import models
from django.core.files.base import ContentFile
from django.utils import timezone
from django.utils.text import slugify
from authentication.models import Tenant


def _event_organizer_and_slug(event):
    if event and event.tenant_id and event.tenant:
        organizer = slugify(event.tenant.name) or f"tenant-{event.tenant_id}"
    else:
        organizer = "unassigned"
    event_slug = event.slug if (event and event.slug) else "unassigned"
    return organizer, event_slug


def event_thumbnail_path(instance, filename):
    organizer, event_slug = _event_organizer_and_slug(instance)
    return f"covers/{organizer}/{event_slug}/{filename}"


def event_watermark_path(instance, filename):
    organizer, event_slug = _event_organizer_and_slug(instance)
    return f"watermarks/{organizer}/{event_slug}/{filename}"


def photo_original_path(instance, filename):
    organizer, event_slug = _event_organizer_and_slug(instance.event)
    return f"events/{organizer}/{event_slug}/{filename}"


def photo_thumbnail_path(instance, filename):
    organizer, event_slug = _event_organizer_and_slug(instance.event)
    return f"thumbnails/{organizer}/{event_slug}/{filename}"


class Event(models.Model):
    """
    Studio Event containing photos, public guest links, and face clusters.
    """
    AI_STATUS_CHOICES = [
        ("pending", "Pending"),
        ("processing", "Processing"),
        ("ready", "Ready"),
        ("failed", "Failed"),
    ]

    tenant = models.ForeignKey(
        Tenant,
        on_delete=models.CASCADE,
        related_name="events",
    )
    name = models.CharField(max_length=200)
    slug = models.SlugField(max_length=255, unique=True, null=True, blank=True)
    event_type = models.CharField(max_length=100, blank=True, default="")
    location = models.CharField(max_length=200, blank=True, default="")
    description = models.TextField(null=True, blank=True)
    thumbnail = models.ImageField(
        upload_to=event_thumbnail_path,
        null=True,
        blank=True,
    )
    event_date = models.DateField(null=True, blank=True)
    compression_percentage = models.IntegerField(default=100)
    default_preset = models.CharField(max_length=100, default="original", blank=True)
    default_preset_settings = models.JSONField(default=dict, blank=True)

    # Watermark Settings (aligned with Photona-Trail)
    watermark_enabled = models.BooleanField(default=False)
    watermark_type = models.CharField(max_length=20, default="text")
    watermark_text = models.CharField(max_length=120, blank=True, default="")
    watermark_image = models.ImageField(upload_to=event_watermark_path, null=True, blank=True)
    watermark_position = models.CharField(max_length=30, default="bottom-right")
    watermark_opacity = models.IntegerField(default=75)
    watermark_size = models.IntegerField(default=25)

    expires_at = models.DateTimeField(null=True, blank=True)
    public_token = models.UUIDField(
        default=uuid.uuid4,
        unique=True,
        editable=False,
    )
    is_active = models.BooleanField(default=True)
    ai_status = models.CharField(
        max_length=20,
        choices=AI_STATUS_CHOICES,
        default="pending",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def save(self, *args, **kwargs):
        if not self.slug:
            base = slugify(self.name) or "event"
            self.slug = f"{base}-{uuid.uuid4().hex[:4]}"
        super().save(*args, **kwargs)

    @property
    def is_expired(self):
        if not self.expires_at:
            return False
        return timezone.now() > self.expires_at

    def get_watermark_config(self):
        if not self.watermark_enabled:
            return None
        return {
            "enabled": True,
            "type": self.watermark_type or "text",
            "text": self.watermark_text or self.name,
            "image_url": self.watermark_image.url if self.watermark_image else None,
            "position": self.watermark_position or "bottom-right",
            "opacity": self.watermark_opacity or 75,
            "size": self.watermark_size or 25,
        }

    def __str__(self):
        return f"{self.name} (Tenant: {self.tenant.name})"

    @property
    def cover_url(self):
        if self.thumbnail:
            try:
                return self.thumbnail.url
            except Exception:
                pass
        latest_photo = self.photos.order_by("-uploaded_at").first()
        if latest_photo:
            return latest_photo.thumbnail_url
        return None


class EventPhoto(models.Model):
    """
    Individual photograph uploaded to an Event.
    """
    STATUS_CHOICES = [
        ("pending", "Pending"),
        ("processing", "Processing"),
        ("completed", "Completed"),
        ("failed", "Failed"),
    ]

    event = models.ForeignKey(
        Event,
        on_delete=models.CASCADE,
        related_name="photos",
    )
    image = models.ImageField(upload_to=photo_original_path)
    thumbnail = models.ImageField(
        upload_to=photo_thumbnail_path,
        null=True,
        blank=True,
    )
    file_name = models.CharField(max_length=255, blank=True)
    file_hash = models.CharField(max_length=64, db_index=True)
    file_size = models.PositiveIntegerField(default=0)  # in bytes
    width = models.PositiveIntegerField(null=True, blank=True)
    height = models.PositiveIntegerField(null=True, blank=True)
    processing_status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default="pending",
    )
    face_count = models.PositiveIntegerField(default=0)
    preset_name = models.CharField(max_length=100, default="original", blank=True)
    preset_settings = models.JSONField(default=dict, blank=True)
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-uploaded_at"]

    def __str__(self):
        return f"Photo {self.id} for {self.event.name}"

    @property
    def thumbnail_url(self):
        if self.thumbnail:
            try:
                return self.thumbnail.url
            except Exception:
                pass
        if self.image:
            try:
                return self.image.url
            except Exception:
                pass
        return None

    def save(self, *args, **kwargs):
        # Generate hash and thumbnail on initial save if image is present
        if self.image and not self.file_hash:
            try:
                self.image.seek(0)
                content = self.image.read()
                self.file_hash = hashlib.sha256(content).hexdigest()
                self.file_size = len(content)

                # Read image dimensions & generate thumbnail (respecting EXIF orientation)
                with Image.open(io.BytesIO(content)) as img:
                    img = ImageOps.exif_transpose(img)
                    self.width, self.height = img.size

                    # Create thumbnail
                    thumb_img = img.copy()
                    thumb_img.thumbnail((600, 600), Image.Resampling.LANCZOS)
                    thumb_io = io.BytesIO()
                    img_format = img.format if img.format in ["JPEG", "PNG", "WEBP"] else "JPEG"
                    if img_format == "JPEG":
                        thumb_img = thumb_img.convert("RGB")
                    thumb_img.save(thumb_io, format=img_format, quality=85)
                    thumb_filename = f"thumb_{os.path.basename(self.image.name)}"
                    self.thumbnail.save(thumb_filename, ContentFile(thumb_io.getvalue()), save=False)

                self.image.seek(0)
            except Exception:
                pass

        super().save(*args, **kwargs)


class PhotoUploadSession(models.Model):
    """
    Session tracking multi-file or chunked uploads.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    event = models.ForeignKey(
        Event,
        on_delete=models.CASCADE,
        related_name="upload_sessions",
    )
    total_files = models.PositiveIntegerField(default=0)
    uploaded_files = models.PositiveIntegerField(default=0)
    status = models.CharField(max_length=20, default="in_progress")
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"UploadSession {self.id} ({self.status})"


class PhotoUploadChunk(models.Model):
    """
    Binary chunk fragment for large resumable photo uploads.
    """
    session = models.ForeignKey(
        PhotoUploadSession,
        on_delete=models.CASCADE,
        related_name="chunks",
    )
    chunk_index = models.PositiveIntegerField()
    total_chunks = models.PositiveIntegerField()
    file = models.FileField(upload_to="events/chunks/")
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["chunk_index"]
        unique_together = ("session", "chunk_index")

