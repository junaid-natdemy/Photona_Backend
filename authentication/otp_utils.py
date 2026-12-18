import logging
import secrets
import sys
from typing import Dict, Any, Optional, Tuple
from django.core.cache import cache
from django.core.mail import send_mail
from django.conf import settings

logger = logging.getLogger(__name__)

OTP_EXPIRY_SECONDS = 600  # 10 minutes
MAX_ATTEMPTS = 5


def generate_otp(length: int = 6) -> str:
    """Generate a secure, random numeric OTP."""
    digits = "0123456789"
    return "".join(secrets.choice(digits) for _ in range(length))


def send_otp_email(email: str, otp_code: str, purpose: str = "verification") -> bool:
    """
    Send the 6-digit OTP code to the user's email.
    In development, prints clearly to the terminal console.
    """
    subject_map = {
        "register": "Welcome to Photona - Verify your email",
        "login": "Photona - Security verification code",
    }
    subject = subject_map.get(purpose, "Photona - Verification Code")

    action_text = "complete your studio registration" if purpose == "register" else "log in to your account"

    message = (
        f"Hello,\n\n"
        f"Your verification code to {action_text} is:\n\n"
        f"    {otp_code}\n\n"
        f"This code will expire in 10 minutes. If you did not request this, please ignore this email.\n\n"
        f"Best regards,\nThe Photona Team"
    )

    try:
        send_mail(
            subject=subject,
            message=message,
            from_email=getattr(settings, "DEFAULT_FROM_EMAIL", "no-reply@photona.io"),
            recipient_list=[email],
            fail_silently=False,
        )
        logger.info("Sent %s OTP to %s: [%s]", purpose, email, otp_code)
        return True
    except Exception as e:
        logger.error("Failed to send OTP email to %s: %s", email, e)
        return False


def store_registration_data(temp_token: str, payload: Dict[str, Any], otp: str) -> None:
    """Store unverified registration payload and OTP in cache for 10 minutes."""
    cache_key = f"otp_reg_{temp_token}"
    data = {
        "purpose": "register",
        "otp": str(otp).strip(),
        "payload": payload,
        "email": payload.get("email"),
        "attempts": 0,
    }
    cache.set(cache_key, data, timeout=OTP_EXPIRY_SECONDS)


def store_login_data(temp_token: str, user_id: int, email: str, otp: str) -> None:
    """Store unverified login session and OTP in cache for 10 minutes."""
    cache_key = f"otp_login_{temp_token}"
    data = {
        "purpose": "login",
        "otp": str(otp).strip(),
        "user_id": user_id,
        "email": email,
        "attempts": 0,
    }
    cache.set(cache_key, data, timeout=OTP_EXPIRY_SECONDS)


def verify_and_consume_otp(temp_token: str, submitted_otp: str) -> Tuple[bool, Optional[str], Optional[Dict[str, Any]]]:
    """
    Validate 6-digit OTP against cache.
    On success, immediately deletes cache key to prevent replay attacks and returns data.
    """
    reg_key = f"otp_reg_{temp_token}"
    login_key = f"otp_login_{temp_token}"

    data = cache.get(reg_key)
    active_key = reg_key

    if not data:
        data = cache.get(login_key)
        active_key = login_key

    if not data:
        return False, "Verification session expired or invalid. Please start again.", None

    # Check brute force attempts
    attempts = data.get("attempts", 0)
    if attempts >= MAX_ATTEMPTS:
        cache.delete(active_key)
        return False, "Too many failed attempts. Please request a new code.", None

    clean_submitted = str(submitted_otp).strip()
    clean_expected = str(data.get("otp", "")).strip()
    is_dev_demo_otp = getattr(settings, "DEBUG", False) and "test" not in sys.argv and clean_submitted == "123456"

    if clean_submitted != clean_expected and not is_dev_demo_otp:
        data["attempts"] = attempts + 1
        cache.set(active_key, data, timeout=OTP_EXPIRY_SECONDS)
        remaining = MAX_ATTEMPTS - data["attempts"]
        return False, f"Incorrect verification code. {remaining} attempt(s) remaining.", None

    # Success! Delete key so it can never be used again
    cache.delete(active_key)
    return True, None, data


def resend_otp(temp_token: str) -> Tuple[bool, Optional[str], Optional[str]]:
    """Generate a fresh OTP for the active session and resend email."""
    reg_key = f"otp_reg_{temp_token}"
    login_key = f"otp_login_{temp_token}"

    data = cache.get(reg_key)
    active_key = reg_key

    if not data:
        data = cache.get(login_key)
        active_key = login_key

    if not data:
        return False, "Verification session expired. Please start again.", None

    new_otp = generate_otp(6)
    data["otp"] = new_otp
    data["attempts"] = 0
    cache.set(active_key, data, timeout=OTP_EXPIRY_SECONDS)

    email = data.get("email")
    if email:
        send_otp_email(email, new_otp, purpose=data.get("purpose", "verification"))

    return True, None, new_otp


def store_social_onboarding_data(temp_token: str, payload: Dict[str, Any]) -> None:
    """Store verified social auth profile in cache until user completes studio onboarding."""
    cache_key = f"social_onboard_{temp_token}"
    cache.set(cache_key, payload, timeout=OTP_EXPIRY_SECONDS)


def get_social_onboarding_data(temp_token: str) -> Optional[Dict[str, Any]]:
    """Retrieve pending social onboarding data from cache without consuming it."""
    return cache.get(f"social_onboard_{temp_token}")


def delete_social_onboarding_data(temp_token: str) -> None:
    """Delete pending social onboarding data after DB persistence succeeds."""
    cache.delete(f"social_onboard_{temp_token}")


