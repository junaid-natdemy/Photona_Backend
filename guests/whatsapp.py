import logging
import re
import requests
from django.conf import settings

logger = logging.getLogger(__name__)


def format_whatsapp_phone(raw_phone: str):
    """
    Normalize phone number to standard format with country code (no leading +).
    If raw_phone explicitly starts with '+' (e.g. '+6581234567', '+971501234567'),
    preserve the supplied country code without forcing '91' on 10-digit totals.
    """
    if not raw_phone:
        return None
    raw_str = str(raw_phone).strip()
    has_plus = raw_str.startswith("+")
    digits = re.sub(r"\D", "", raw_str)
    if not digits or len(digits) < 7 or len(digits) > 15:
        return None
    if has_plus:
        return digits
    if len(digits) == 10:
        return f"91{digits}"
    if len(digits) == 11 and digits.startswith("0"):
        return f"91{digits[1:]}"
    if len(digits) == 12 and digits.startswith("91"):
        return digits
    return digits


def send_whatsapp_template_message(phone: str, name: str, link_url: str):
    """
    Send WhatsApp template message via Natdemy WhatsApp API when
    ENABLE_WHATSAPP_LINK_SEND=True; otherwise simulate cleanly in dev mode.
    """
    formatted_phone = format_whatsapp_phone(phone)
    if not formatted_phone:
        return False, {"simulated": False, "message": "Invalid phone number"}

    is_enabled = getattr(settings, "ENABLE_WHATSAPP_LINK_SEND", False)
    if not is_enabled:
        logger.info(
            "[WhatsApp][SIMULATED] Would send template to %s (%s): %s",
            formatted_phone,
            name,
            link_url,
        )
        return True, {
            "success": True,
            "simulated": True,
            "message": "WhatsApp delivery simulated (ENABLE_WHATSAPP_LINK_SEND=False).",
        }

    api_url = getattr(settings, "WAPP_API_URL", "https://wapp.natdemy.com/api/v1/messages/template")
    api_key = getattr(settings, "WAPP_API_KEY", "")
    api_secret = getattr(settings, "WAPP_API_SECRET", "")
    template_name = getattr(settings, "WAPP_TEMPLATE_NAME", "sahodhaya_1")
    language_code = getattr(settings, "WAPP_LANGUAGE", "en_US")
    contact_name = (name or "Guest").strip()

    headers = {
        "X-API-Key": api_key,
        "X-API-Secret": api_secret,
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    payload = {
        "phone": formatted_phone,
        "name": contact_name,
        "template": template_name,
        "language": language_code,
        "body_params": [contact_name, str(link_url)],
    }

    try:
        response = requests.post(api_url, headers=headers, json=payload, timeout=12)
        resp_data = response.json() if response.content else {}
        if response.status_code in (200, 201) and resp_data.get("success", True):
            return True, resp_data
        err_msg = resp_data.get("message") or response.text or f"HTTP {response.status_code}"
        logger.error("[WhatsApp] Failed to send to %s: %s", formatted_phone, err_msg)
        return False, {"message": err_msg}
    except Exception as e:
        logger.error("[WhatsApp] Exception sending to %s: %s", formatted_phone, e)
        return False, {"message": str(e)}
