from rest_framework import serializers
from django.contrib.auth import authenticate
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction

from .models import User, Tenant


class TenantSerializer(serializers.ModelSerializer):
    class Meta:
        model = Tenant
        fields = ["id", "name", "email", "phone", "is_active", "created_at"]


class UserSerializer(serializers.ModelSerializer):
    tenant = TenantSerializer(read_only=True)
    businessName = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = ["id", "username", "email", "first_name", "last_name", "phone", "role", "tenant", "businessName"]

    def get_businessName(self, obj):
        return obj.tenant.name if obj.tenant else ""


class UserProfileUpdateSerializer(serializers.ModelSerializer):
    tenant_name = serializers.CharField(max_length=150, required=False, write_only=True)
    businessName = serializers.CharField(max_length=150, required=False, write_only=True)
    tenant_phone = serializers.CharField(max_length=20, required=False, write_only=True)

    class Meta:
        model = User
        fields = ["email", "first_name", "last_name", "phone", "tenant_name", "businessName", "tenant_phone"]

    def update(self, instance, validated_data):
        tenant_name = validated_data.pop("businessName", None) or validated_data.pop("tenant_name", None)
        tenant_phone = validated_data.pop("tenant_phone", None)

        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        instance.save()

        if instance.tenant and (tenant_name or tenant_phone):
            if tenant_name:
                instance.tenant.name = tenant_name
            if tenant_phone:
                instance.tenant.phone = tenant_phone
            instance.tenant.save()

        return instance


class RegisterSerializer(serializers.Serializer):
    username = serializers.CharField(max_length=150)
    email = serializers.EmailField()
    password = serializers.CharField(write_only=True)
    password_confirm = serializers.CharField(write_only=True, required=False)
    confirmPassword = serializers.CharField(write_only=True, required=False)
    tenant_name = serializers.CharField(max_length=150, required=False)
    businessName = serializers.CharField(max_length=150, required=False)
    phone = serializers.CharField(max_length=20, required=False, allow_blank=True)

    def validate_username(self, value):
        if User.objects.filter(username__iexact=value).exists():
            raise serializers.ValidationError("This username is already taken.")
        return value

    def validate_email(self, value):
        if User.objects.filter(email__iexact=value).exists():
            raise serializers.ValidationError("This email address is already registered.")
        if Tenant.objects.filter(email__iexact=value).exists():
            raise serializers.ValidationError("This email address is already registered with another studio.")
        return value

    def validate(self, attrs):
        password = attrs.get("password")
        password_confirm = attrs.get("password_confirm") or attrs.get("confirmPassword")
        tenant_name = attrs.get("tenant_name") or attrs.get("businessName")

        if not tenant_name:
            raise serializers.ValidationError({"businessName": "Studio or business name is required."})
        attrs["tenant_name"] = tenant_name

        if not password_confirm:
            raise serializers.ValidationError({"confirmPassword": "Please confirm your password."})

        if password != password_confirm:
            raise serializers.ValidationError({"confirmPassword": "Passwords do not match."})

        try:
            validate_password(password)
        except DjangoValidationError as e:
            raise serializers.ValidationError({"password": list(e.messages)})

        return attrs

    def create(self, validated_data):
        with transaction.atomic():
            tenant = Tenant.objects.create(
                name=validated_data["tenant_name"],
                email=validated_data["email"],
                phone=validated_data.get("phone", ""),
            )
            user = User.objects.create_user(
                username=validated_data["username"],
                email=validated_data["email"],
                password=validated_data["password"],
                role="tenant_admin",
                tenant=tenant,
                phone=validated_data.get("phone", ""),
            )
        return user


class LoginSerializer(serializers.Serializer):
    email = serializers.EmailField(required=False)
    username = serializers.CharField(required=False)
    identifier = serializers.CharField(required=False)
    password = serializers.CharField(write_only=True)

    def validate(self, attrs):
        raw_identity = (attrs.get("email") or attrs.get("identifier") or attrs.get("username") or "").strip()
        password = attrs.get("password", "")

        if not raw_identity or not password:
            raise serializers.ValidationError("Please provide both email and password.")

        login_username = raw_identity
        # If user entered an email address, lookup their username
        if "@" in raw_identity:
            try:
                user_match = User.objects.get(email__iexact=raw_identity)
                login_username = user_match.username
            except (User.DoesNotExist, User.MultipleObjectsReturned):
                pass

        user = authenticate(username=login_username, password=password)

        # Fallback: if username lookup failed, try finding user by email
        if not user and "@" not in raw_identity:
            try:
                user_match = User.objects.get(email__iexact=raw_identity)
                user = authenticate(username=user_match.username, password=password)
            except (User.DoesNotExist, User.MultipleObjectsReturned):
                pass

        if not user:
            raise serializers.ValidationError("Invalid email or password.")

        if not user.is_active:
            raise serializers.ValidationError("This account has been deactivated.")

        attrs["user"] = user
        return attrs


class VerifyOTPSerializer(serializers.Serializer):
    temp_token = serializers.CharField(help_text="Temporary session token received from register/login")
    otp = serializers.CharField(min_length=6, max_length=6, help_text="6-digit verification code")


class ResendOTPSerializer(serializers.Serializer):
    temp_token = serializers.CharField(help_text="Temporary session token")



class PasswordChangeSerializer(serializers.Serializer):
    old_password = serializers.CharField(write_only=True)
    new_password = serializers.CharField(write_only=True)
    new_password_confirm = serializers.CharField(write_only=True)

    def validate_old_password(self, value):
        user = self.context["request"].user
        if not user.check_password(value):
            raise serializers.ValidationError("Current password does not match.")
        return value

    def validate(self, attrs):
        new_password = attrs.get("new_password")
        new_password_confirm = attrs.get("new_password_confirm")

        if new_password != new_password_confirm:
            raise serializers.ValidationError({"new_password_confirm": "New passwords do not match."})

        try:
            validate_password(new_password, self.context["request"].user)
        except DjangoValidationError as e:
            raise serializers.ValidationError({"new_password": list(e.messages)})

        return attrs


class LogoutSerializer(serializers.Serializer):
    refresh = serializers.CharField(required=False, help_text="Optional refresh token to blacklist.")


class SocialAuthSerializer(serializers.Serializer):
    token = serializers.JSONField(help_text="OAuth access_token, id_token, or provider payload")


class CompleteOnboardingSerializer(serializers.Serializer):
    username = serializers.CharField(max_length=150)
    businessName = serializers.CharField(max_length=150, required=False)
    tenant_name = serializers.CharField(max_length=150, required=False)
    phone = serializers.CharField(max_length=20, required=False, allow_blank=True)

    def validate_username(self, value):
        cleaned = value.strip()
        if len(cleaned) < 3:
            raise serializers.ValidationError("Username must be at least 3 characters.")
        if User.objects.filter(username__iexact=cleaned).exists():
            raise serializers.ValidationError("This username is already taken.")
        return cleaned

    def validate(self, attrs):
        tenant_name = (attrs.get("businessName") or attrs.get("tenant_name") or "").strip()
        if len(tenant_name) < 2:
            raise serializers.ValidationError({"businessName": "Business or studio name must be at least 2 characters."})
        attrs["tenant_name"] = tenant_name
        return attrs


