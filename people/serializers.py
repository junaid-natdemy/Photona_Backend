from rest_framework import serializers
from events.serializers import EventPhotoSerializer
from .models import EventPerson


class EventPersonSerializer(serializers.ModelSerializer):
    face_thumbnail_url = serializers.SerializerMethodField()
    photo_count = serializers.IntegerField(read_only=True)

    class Meta:
        model = EventPerson
        fields = [
            "id",
            "name",
            "is_named",
            "face_thumbnail_url",
            "photo_count",
            "face_count",
            "created_at",
            "updated_at",
        ]

    def get_face_thumbnail_url(self, obj):
        url = obj.avatar_url
        if url:
            request = self.context.get("request")
            if request:
                return request.build_absolute_uri(url)
            return url
        return None


class RenamePersonSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=100)

    def validate_name(self, value):
        cleaned = value.strip()
        if not cleaned:
            raise serializers.ValidationError("Name cannot be empty.")
        return cleaned


class PersonPhotosResponseSerializer(serializers.Serializer):
    person = EventPersonSerializer()
    photos = EventPhotoSerializer(many=True)


class ReclusterResponseSerializer(serializers.Serializer):
    message = serializers.CharField()
    event_id = serializers.IntegerField()


class MergePeopleSerializer(serializers.Serializer):
    target_person_id = serializers.IntegerField()
    source_person_ids = serializers.ListField(
        child=serializers.IntegerField(),
        min_length=1,
    )
    new_name = serializers.CharField(max_length=100, required=False, allow_blank=True)

