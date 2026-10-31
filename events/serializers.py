from rest_framework import serializers
from django.db.models import Sum
from .models import Event, EventPhoto, PhotoUploadSession, PhotoUploadChunk


class EventPhotoSerializer(serializers.ModelSerializer):
    original_url = serializers.SerializerMethodField()
    thumbnail_url = serializers.SerializerMethodField()

    class Meta:
        model = EventPhoto
        fields = [
            "id",
            "file_name",
            "original_url",
            "thumbnail_url",
            "file_size",
            "width",
            "height",
            "processing_status",
            "face_count",
            "uploaded_at",
        ]

    def get_original_url(self, obj):
        if obj.image:
            try:
                request = self.context.get("request")
                if request:
                    return request.build_absolute_uri(obj.image.url)
                return obj.image.url
            except Exception:
                pass
        return None

    def get_thumbnail_url(self, obj):
        url = obj.thumbnail_url
        if url:
            request = self.context.get("request")
            if request:
                return request.build_absolute_uri(url)
            return url
        return None


class EventListSerializer(serializers.ModelSerializer):
    cover_url = serializers.SerializerMethodField()
    photo_count = serializers.IntegerField(read_only=True)

    class Meta:
        model = Event
        fields = [
            "id",
            "name",
            "description",
            "event_date",
            "public_token",
            "is_active",
            "ai_status",
            "cover_url",
            "photo_count",
            "created_at",
            "updated_at",
        ]

    def get_cover_url(self, obj):
        url = obj.cover_url
        if url:
            request = self.context.get("request")
            if request:
                return request.build_absolute_uri(url)
            return url
        return None


class EventDetailSerializer(serializers.ModelSerializer):
    cover_url = serializers.SerializerMethodField()
    stats = serializers.SerializerMethodField()

    class Meta:
        model = Event
        fields = [
            "id",
            "name",
            "description",
            "event_date",
            "public_token",
            "is_active",
            "ai_status",
            "cover_url",
            "stats",
            "created_at",
            "updated_at",
        ]

    def get_cover_url(self, obj):
        url = obj.cover_url
        if url:
            request = self.context.get("request")
            if request:
                return request.build_absolute_uri(url)
            return url
        return None

    def get_stats(self, obj):
        photos = obj.photos.all()
        total_photos = photos.count()
        completed = photos.filter(processing_status="completed").count()
        processing = photos.filter(processing_status="processing").count()
        total_storage = photos.aggregate(total=Sum("file_size"))["total"] or 0

        return {
            "total_photos": total_photos,
            "completed_photos": completed,
            "processing_photos": processing,
            "total_storage_bytes": total_storage,
            "total_storage_mb": round(total_storage / (1024 * 1024), 2),
        }


class EventCreateUpdateSerializer(serializers.ModelSerializer):
    class Meta:
        model = Event
        fields = ["name", "description", "event_date", "thumbnail", "is_active"]

    def create(self, validated_data):
        user = self.context["request"].user
        return Event.objects.create(tenant=user.tenant, **validated_data)


class PhotoUploadResponseSerializer(serializers.Serializer):
    message = serializers.CharField()
    uploaded_count = serializers.IntegerField()
    photos = EventPhotoSerializer(many=True)


class BulkDeletePhotosSerializer(serializers.Serializer):
    photo_ids = serializers.ListField(
        child=serializers.IntegerField(),
        allow_empty=False,
        help_text="Array of photo IDs to delete.",
    )


class AIProcessingStatusSerializer(serializers.Serializer):
    event_id = serializers.IntegerField()
    ai_status = serializers.CharField()
    total_photos = serializers.IntegerField()
    processed_photos = serializers.IntegerField()
    progress_percentage = serializers.FloatField()
    faces_detected = serializers.IntegerField()


class ChunkUploadSerializer(serializers.Serializer):
    upload_id = serializers.UUIDField(help_text="Upload session UUID")
    chunk_index = serializers.IntegerField(min_value=0)
    total_chunks = serializers.IntegerField(min_value=1)
    file = serializers.FileField()


class CompleteUploadSerializer(serializers.Serializer):
    upload_id = serializers.UUIDField(help_text="Upload session UUID to finalize")

