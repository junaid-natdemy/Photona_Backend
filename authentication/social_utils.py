import logging
from typing import Any, Dict, Optional

import jwt
import requests
from django.conf import settings
from django.core.cache import cache

logger = logging.getLogger(__name__)

GOOGLE_USERINFO_URL = "https://www.googleapis.com/oauth2/v3/userinfo"
GOOGLE_TOKENINFO_URL = "https://oauth2.googleapis.com/tokeninfo"
APPLE_KEYS_URL = "https://appleid.apple.com/auth/keys"
APPLE_ISSUER = "https://appleid.apple.com"
APPLE_KEYS_CACHE_KEY = "apple_public_jwks"


def verify_google_token(raw_token: Any) -> Dict[str, str]:
    """
    Verify a Google OAuth access_token or id_token (JWT) and return normalized user info.
    Raises ValueError if verification fails or email is unverified.
    """
    token = raw_token
    if isinstance(raw_token, dict):
        token = raw_token.get("access_token") or raw_token.get("credential") or raw_token.get("id_token")

    if not token or not isinstance(token, str):
        raise ValueError("Missing Google authentication token.")

    # JWT id_token has 3 dot-separated segments
    if token.count(".") == 2:
        try:
            resp = requests.get(GOOGLE_TOKENINFO_URL, params={"id_token": token}, timeout=10)
        except requests.RequestException as exc:
            logger.error("Google tokeninfo request failed: %s", exc)
            raise ValueError("Unable to reach Google authentication servers.") from exc

        if resp.status_code != 200:
            raise ValueError("Invalid or expired Google ID token.")

        payload = resp.json()
        expected_client_id = getattr(settings, "GOOGLE_CLIENT_ID", "")
        if expected_client_id and payload.get("aud") != expected_client_id:
            raise ValueError("Google token audience mismatch.")

        email_verified = payload.get("email_verified") in (True, "true", "True")
        email = (payload.get("email") or "").strip().lower()
        if not email or not email_verified:
            raise ValueError("Google account email is not verified.")

        return {
            "email": email,
            "first_name": (payload.get("given_name") or "").strip(),
            "last_name": (payload.get("family_name") or "").strip(),
            "provider": "google",
        }

    # Standard OAuth2 access_token
    try:
        resp = requests.get(
            GOOGLE_USERINFO_URL,
            headers={"Authorization": f"Bearer {token}"},
            timeout=10,
        )
    except requests.RequestException as exc:
        logger.error("Google userinfo request failed: %s", exc)
        raise ValueError("Unable to reach Google authentication servers.") from exc

    if resp.status_code != 200:
        raise ValueError("Invalid or expired Google access token.")

    payload = resp.json()
    email = (payload.get("email") or "").strip().lower()
    email_verified = payload.get("email_verified", True) in (True, "true", "True")
    if not email or not email_verified:
        raise ValueError("Google account email is not verified.")

    return {
        "email": email,
        "first_name": (payload.get("given_name") or "").strip(),
        "last_name": (payload.get("family_name") or "").strip(),
        "provider": "google",
    }


def _get_apple_jwks() -> list:
    """Fetch and cache Apple's public JWKS keys for 1 hour."""
    cached = cache.get(APPLE_KEYS_CACHE_KEY)
    if cached:
        return cached

    try:
        resp = requests.get(APPLE_KEYS_URL, timeout=10)
        resp.raise_for_status()
        keys = resp.json().get("keys", [])
    except requests.RequestException as exc:
        logger.error("Failed to fetch Apple JWKS keys: %s", exc)
        raise ValueError("Unable to reach Apple authentication servers.") from exc

    if not keys:
        raise ValueError("Apple public keys unavailable.")

    cache.set(APPLE_KEYS_CACHE_KEY, keys, timeout=3600)
    return keys


def verify_apple_token(raw_token: Any) -> Dict[str, str]:
    """
    Verify an Apple Sign-In id_token JWT using Apple's public JWKS keys.
    Supports string id_token or { id_token, user } payload from Apple JS SDK.
    """
    first_name = ""
    last_name = ""
    id_token: Optional[str] = None

    if isinstance(raw_token, dict):
        id_token = (
            raw_token.get("id_token")
            or raw_token.get("authorization", {}).get("id_token")
        )
        user_info = raw_token.get("user") or {}
        if isinstance(user_info, dict):
            name_obj = user_info.get("name") or {}
            if isinstance(name_obj, dict):
                first_name = (name_obj.get("firstName") or "").strip()
                last_name = (name_obj.get("lastName") or "").strip()
    elif isinstance(raw_token, str):
        id_token = raw_token

    if not id_token:
        raise ValueError("Missing Apple ID token.")

    try:
        header = jwt.get_unverified_header(id_token)
    except jwt.InvalidTokenError as exc:
        raise ValueError("Malformed Apple ID token.") from exc

    kid = header.get("kid")
    alg = header.get("alg", "RS256")
    keys = _get_apple_jwks()
    matching_jwk = next((k for k in keys if k.get("kid") == kid), None)

    if not matching_jwk:
        # Refresh cache once in case Apple rotated keys
        cache.delete(APPLE_KEYS_CACHE_KEY)
        keys = _get_apple_jwks()
        matching_jwk = next((k for k in keys if k.get("kid") == kid), None)

    if not matching_jwk:
        raise ValueError("Apple signing key not found.")

    try:
        public_key = jwt.PyJWK.from_dict(matching_jwk).key
        expected_aud = getattr(settings, "APPLE_CLIENT_ID", "")
        decode_kwargs: Dict[str, Any] = {
            "algorithms": [alg],
            "issuer": APPLE_ISSUER,
            "options": {"verify_aud": bool(expected_aud)},
        }
        if expected_aud:
            decode_kwargs["audience"] = expected_aud

        payload = jwt.decode(id_token, public_key, **decode_kwargs)
    except jwt.ExpiredSignatureError as exc:
        raise ValueError("Apple ID token has expired.") from exc
    except jwt.InvalidTokenError as exc:
        raise ValueError("Invalid Apple ID token.") from exc

    email = (payload.get("email") or "").strip().lower()
    if not email:
        raise ValueError("Email permission is required from Apple Sign-In.")

    return {
        "email": email,
        "first_name": first_name,
        "last_name": last_name,
        "provider": "apple",
    }
