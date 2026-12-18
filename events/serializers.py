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
            "preset_name",
            "preset_settings",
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


def _resolve_url(context, url):
    if not url:
        return None
    request = context.get("request")
    return request.build_absolute_uri(url) if request else url


class EventListSerializer(serializers.ModelSerializer):
    cover_url = serializers.SerializerMethodField()
    photo_count = serializers.IntegerField(read_only=True, default=0)
    people_count = serializers.IntegerField(read_only=True, default=0)
    total_storage_bytes = serializers.SerializerMethodField()

    class Meta:
        model = Event
        fields = [
            "id",
            "slug",
            "name",
            "event_type",
            "location",
            "description",
            "event_date",
            "compression_percentage",
            "public_token",
            "is_active",
            "ai_status",
            "cover_url",
            "photo_count",
            "people_count",
            "total_storage_bytes",
            "expires_at",
            "created_at",
            "updated_at",
        ]

    def get_cover_url(self, obj):
        return _resolve_url(self.context, obj.cover_url)

    def get_total_storage_bytes(self, obj):
        return getattr(obj, "total_storage_bytes", None) or 0


class EventDetailSerializer(serializers.ModelSerializer):
    cover_url = serializers.SerializerMethodField()
    watermark_config = serializers.SerializerMethodField()
    stats = serializers.SerializerMethodField()

    class Meta:
        model = Event
        fields = [
            "id",
            "slug",
            "name",
            "event_type",
            "location",
            "description",
            "event_date",
            "compression_percentage",
            "default_preset",
            "default_preset_settings",
            "watermark_enabled",
            "watermark_config",
            "expires_at",
            "is_expired",
            "public_token",
            "is_active",
            "ai_status",
            "cover_url",
            "stats",
            "created_at",
            "updated_at",
        ]

    def get_cover_url(self, obj):
        return _resolve_url(self.context, obj.cover_url)

    def get_watermark_config(self, obj):
        config = obj.get_watermark_config()
        if config and config.get("image_url"):
            config["image_url"] = _resolve_url(self.context, config["image_url"])
        return config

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
            "people_count": obj.people.count(),
            "total_storage_bytes": total_storage,
            "total_storage_mb": round(total_storage / (1024 * 1024), 2),
        }


class EventCreateUpdateSerializer(serializers.ModelSerializer):
    cover_image = serializers.ImageField(required=False, write_only=True, allow_null=True)
    compression_percentage = serializers.IntegerField(required=False, default=100, min_value=1, max_value=100)

    class Meta:
        model = Event
        fields = [
            "name",
            "event_type",
            "location",
            "description",
            "event_date",
            "thumbnail",
            "cover_image",
            "compression_percentage",
            "default_preset",
            "default_preset_settings",
            "watermark_enabled",
            "watermark_type",
            "watermark_text",
            "watermark_image",
            "watermark_position",
            "watermark_opacity",
            "watermark_size",
            "expires_at",
            "is_active",
        ]

    def validate(self, attrs):
        cover_image = attrs.pop("cover_image", None)
        if cover_image is not None and not attrs.get("thumbnail"):
            attrs["thumbnail"] = cover_image
        # DRF's HTML multipart parser treats omitted BooleanField as False; preserve defaults when omitted
        if "is_active" not in self.initial_data:
            if self.instance is None:
                attrs["is_active"] = True
            else:
                attrs.pop("is_active", None)
        return attrs

    def create(self, validated_data):
        user = self.context["request"].user
        if not user.tenant:
            raise serializers.ValidationError({"detail": "Your account is not linked to a photography studio."})
        return Event.objects.create(tenant=user.tenant, **validated_data)


class PhotoUploadResponseSerializer(serializers.Serializer):
    message = serializers.CharField()
    uploaded_count = serializers.IntegerField()
    photos = EventPhotoSerializer(many=True)


class BulkDeletePhotosSerializer(serializers.Serializer):
    photo_ids = serializers.ListField(
        child=serializers.IntegerField(),
        required=False,
        default=list,
        help_text="Array of photo IDs to delete.",
    )
    delete_all = serializers.BooleanField(
        required=False,
        default=False,
        help_text="Delete all photos in the event when True.",
    )

    def validate(self, attrs):
        if not attrs.get("delete_all") and not attrs.get("photo_ids"):
            raise serializers.ValidationError("Provide photo_ids or set delete_all=True.")
        return attrs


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


class PhotoPresetUpdateSerializer(serializers.Serializer):
    preset_name = serializers.CharField(max_length=100, required=False, allow_blank=True)
    preset_settings = serializers.JSONField(required=False)


class BulkApplyPresetSerializer(serializers.Serializer):
    preset_name = serializers.CharField(max_length=100, default="original", allow_blank=True)
    preset_settings = serializers.JSONField(required=False, default=dict)
    photo_ids = serializers.ListField(child=serializers.IntegerField(), required=False)
    apply_as_event_default = serializers.BooleanField(required=False, default=True)


