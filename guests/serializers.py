from rest_framework import serializers
from events.serializers import EventPhotoSerializer
from .models import EventShareLink, GuestLead
from .qr_utils import generate_qr_code


class EventShareLinkSerializer(serializers.ModelSerializer):
    access_url = serializers.SerializerMethodField()
    qr_code_data_uri = serializers.SerializerMethodField()
    has_pin = serializers.BooleanField(read_only=True)
    is_expired = serializers.BooleanField(read_only=True)

    class Meta:
        model = EventShareLink
        fields = [
            "id",
            "token",
            "label",
            "access_url",
            "qr_code_data_uri",
            "is_all_photos_accessible",
            "allow_upload",
            "allow_back_camera",
            "pin_code",
            "has_pin",
            "expires_at",
            "is_expired",
            "is_active",
            "created_at",
        ]

    def get_access_url(self, obj):
        request = self.context.get("request")
        path = f"/api/public/events/{obj.token}/"
        if request:
            return request.build_absolute_uri(path)
        return path

    def get_qr_code_data_uri(self, obj):
        request = self.context.get("request")
        path = f"/e/{obj.token}/"
        full_url = request.build_absolute_uri(path) if request else path
        try:
            return generate_qr_code(full_url)
        except Exception:
            return None


class CreateShareLinkSerializer(serializers.ModelSerializer):
    class Meta:
        model = EventShareLink
        fields = [
            "label",
            "is_all_photos_accessible",
            "allow_upload",
            "allow_back_camera",
            "pin_code",
            "expires_at",
            "is_active",
        ]


class PublicEventInfoSerializer(serializers.Serializer):
    name = serializers.CharField()
    description = serializers.CharField(allow_null=True)
    event_date = serializers.DateField(allow_null=True)
    cover_url = serializers.CharField(allow_null=True)
    studio_name = serializers.CharField()
    total_photos = serializers.IntegerField()


class PublicEventPortalResponseSerializer(serializers.Serializer):
    event = PublicEventInfoSerializer()
    is_all_photos_accessible = serializers.BooleanField()
    requires_pin = serializers.BooleanField()
    photos = EventPhotoSerializer(many=True)


class SelfieSearchMatchSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    file_name = serializers.CharField()
    thumbnail_url = serializers.CharField(allow_null=True)
    original_url = serializers.CharField(allow_null=True)
    similarity_score = serializers.FloatField()


class SelfieSearchResponseSerializer(serializers.Serializer):
    matched_count = serializers.IntegerField()
    similarity_threshold = serializers.FloatField()
    photos = SelfieSearchMatchSerializer(many=True)


class GuestLeadSerializer(serializers.ModelSerializer):
    selfie_url = serializers.SerializerMethodField()

    class Meta:
        model = GuestLead
        fields = [
            "id",
            "name",
            "age",
            "phone",
            "email",
            "selfie_url",
            "matched_count",
            "whatsapp_sent",
            "created_at",
        ]

    def get_selfie_url(self, obj):
        if obj.selfie:
            request = self.context.get("request")
            return request.build_absolute_uri(obj.selfie.url) if request else obj.selfie.url
        return None
