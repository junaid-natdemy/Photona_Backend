from rest_framework import serializers
from authentication.serializers import TenantSerializer
from events.serializers import EventListSerializer
from .models import ContactInquiry


class DashboardStatsSerializer(serializers.Serializer):
    total_events = serializers.IntegerField()
    active_events = serializers.IntegerField()
    total_photos = serializers.IntegerField()
    processing_photos = serializers.IntegerField()
    completed_photos = serializers.IntegerField()
    total_storage_bytes = serializers.IntegerField()
    total_storage_mb = serializers.FloatField()
    tenant = TenantSerializer(allow_null=True)


class DashboardOverviewSerializer(serializers.Serializer):
    stats = serializers.DictField()
    recent_events = EventListSerializer(many=True)


class CurrentTierSerializer(serializers.Serializer):
    name = serializers.CharField()
    badge = serializers.CharField()
    billing_cycle = serializers.CharField()
    price = serializers.CharField()
    renewal_date = serializers.CharField()
    max_events = serializers.IntegerField()
    max_photos = serializers.IntegerField()
    max_ai_searches = serializers.IntegerField()
    ai_accuracy = serializers.CharField()


class PlansAndUsageSerializer(serializers.Serializer):
    current_tier = CurrentTierSerializer()
    usages = serializers.DictField()
    recent_invoices = serializers.ListField(child=serializers.DictField())


class ContactInquirySerializer(serializers.ModelSerializer):
    class Meta:
        model = ContactInquiry
        fields = ["name", "email", "subject", "message"]

    def validate_name(self, value):
        if not value.strip():
            raise serializers.ValidationError("Please provide your name.")
        return value.strip()

    def validate_message(self, value):
        if not value.strip():
            raise serializers.ValidationError("Please enter your message or question.")
        return value.strip()


class ContactInquiryResponseSerializer(serializers.Serializer):
    status = serializers.CharField()
    message = serializers.CharField()

