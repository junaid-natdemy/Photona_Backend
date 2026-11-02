import os
import uuid
from django.db import models
from events.models import Event, EventPhoto


def person_avatar_path(instance, filename):
    ext = filename.split(".")[-1]
    return f"events/{instance.event_id}/people/{uuid.uuid4().hex[:10]}.{ext}"


class EventPerson(models.Model):
    """
    Represents an individual person/guest detected and grouped across event photos
    via facial recognition clustering.
    """
    event = models.ForeignKey(
        Event,
        on_delete=models.CASCADE,
        related_name="people",
    )
    name = models.CharField(
        max_length=100,
        default="Person",
    )
    is_named = models.BooleanField(default=False)
    avatar = models.ImageField(
        upload_to=person_avatar_path,
        null=True,
        blank=True,
    )
    photos = models.ManyToManyField(
        EventPhoto,
        related_name="people",
        blank=True,
    )
    face_count = models.PositiveIntegerField(
        default=0,
        help_text="Number of facial detection instances for this person.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-face_count", "id"]

    def __str__(self):
        return f"{self.name} ({self.event.name})"

    @property
    def avatar_url(self):
        if self.avatar:
            try:
                return self.avatar.url
            except Exception:
                pass
        first_photo = self.photos.first()
        if first_photo:
            return first_photo.thumbnail_url
        return None

    @property
    def total_photos_count(self):
        return self.photos.count()


class FaceEmbedding(models.Model):
    """
    Stores 512-dimensional face embedding vector extracted from an EventPhoto.
    Used for FAISS similarity search and face clustering into EventPerson groups.
    """
    photo = models.ForeignKey(
        EventPhoto,
        on_delete=models.CASCADE,
        related_name="embeddings",
    )
    person = models.ForeignKey(
        EventPerson,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="embeddings",
    )
    embedding_data = models.JSONField(
        help_text="512-dimensional face embedding vector (list of floats)",
    )
    bbox = models.JSONField(
        null=True,
        blank=True,
        help_text="[x1, y1, x2, y2] bounding box coordinates in original photo",
    )
    detection_score = models.FloatField(default=0.0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]

    def __str__(self):
        return f"FaceEmbedding for Photo #{self.photo_id} (Person: {self.person_id or 'None'})"

    def get_numpy_embedding(self):
        import numpy as np
        return np.array(self.embedding_data, dtype=np.float32)

