import base64
import hashlib
import hmac
import json
import ssl
import urllib.error
import urllib.request
import uuid
from django.conf import settings

try:
    import certifi
except ImportError:
    certifi = None


def is_razorpay_configured() -> bool:
    return bool(
        getattr(settings, "RAZORPAY_KEY_ID", "")
        and getattr(settings, "RAZORPAY_KEY_SECRET", "")
    )


def _razorpay_request(method: str, path: str, payload: dict | None = None) -> dict:
    key_id = getattr(settings, "RAZORPAY_KEY_ID", "")
    key_secret = getattr(settings, "RAZORPAY_KEY_SECRET", "")
    auth_token = base64.b64encode(f"{key_id}:{key_secret}".encode("utf-8")).decode("utf-8")

    url = f"https://api.razorpay.com/v1{path}"
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={
            "Authorization": f"Basic {auth_token}",
            "Content-Type": "application/json",
        },
    )
    ssl_ctx = (
        ssl.create_default_context(cafile=certifi.where())
        if certifi is not None
        else ssl.create_default_context()
    )
    with urllib.request.urlopen(req, timeout=15, context=ssl_ctx) as resp:
        return json.loads(resp.read().decode("utf-8"))


def create_razorpay_order(amount_inr: float, receipt: str, notes: dict | None = None) -> dict:
    """
    Create a Razorpay Order (in paise). Falls back to simulated order in DEBUG mode
    when RAZORPAY_KEY_ID/SECRET are not set locally.
    """
    amount_paise = int(round(float(amount_inr) * 100))
    if not is_razorpay_configured():
        return {
            "id": f"order_sim_{uuid.uuid4().hex[:14]}",
            "amount": amount_paise,
            "currency": "INR",
            "receipt": receipt,
            "key_id": "rzp_test_simulated",
            "simulated": True,
        }

    resp = _razorpay_request(
        "POST",
        "/orders",
        {
            "amount": amount_paise,
            "currency": "INR",
            "receipt": receipt[:40],
            "notes": notes or {},
        },
    )
    return {
        "id": resp["id"],
        "amount": resp["amount"],
        "currency": resp.get("currency", "INR"),
        "receipt": resp.get("receipt", receipt),
        "key_id": getattr(settings, "RAZORPAY_KEY_ID", ""),
        "simulated": False,
    }


def verify_razorpay_payment_signature(
    order_id: str,
    payment_id: str,
    signature: str,
) -> bool:
    if not is_razorpay_configured():
        # Allow local dev simulation when Razorpay keys are absent in DEBUG
        return bool(getattr(settings, "DEBUG", False) and str(order_id).startswith("order_sim_"))

    secret = getattr(settings, "RAZORPAY_KEY_SECRET", "").encode("utf-8")
    msg = f"{order_id}|{payment_id}".encode("utf-8")
    expected = hmac.new(secret, msg, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature or "")


def verify_razorpay_subscription_signature(
    subscription_id: str,
    payment_id: str,
    signature: str,
) -> bool:
    if not is_razorpay_configured():
        return bool(getattr(settings, "DEBUG", False) and str(subscription_id).startswith("sub_sim_"))

    secret = getattr(settings, "RAZORPAY_KEY_SECRET", "").encode("utf-8")
    # Razorpay subscription checkout signs: payment_id + "|" + subscription_id
    msg = f"{payment_id}|{subscription_id}".encode("utf-8")
    expected = hmac.new(secret, msg, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature or "")


def get_or_create_razorpay_plan(plan, billing_cycle: str) -> str:
    """
    Ensure a Razorpay Plan exists for the given SubscriptionPlan and billing_cycle ('monthly'|'yearly').
    Caches the Razorpay plan ID on the SubscriptionPlan row.
    """
    is_yearly = billing_cycle == "yearly"
    field_name = "razorpay_yearly_plan_id" if is_yearly else "razorpay_monthly_plan_id"
    existing_id = getattr(plan, field_name, "") or ""
    if existing_id:
        return existing_id

    amount_inr = float(plan.price_yearly if is_yearly else plan.price_monthly)
    amount_paise = int(round(amount_inr * 100))
    resp = _razorpay_request(
        "POST",
        "/plans",
        {
            "period": "yearly" if is_yearly else "monthly",
            "interval": 1,
            "item": {
                "name": f"FraYou {plan.name} ({'Yearly' if is_yearly else 'Monthly'})",
                "amount": amount_paise,
                "currency": plan.currency or "INR",
                "description": (plan.description or f"FraYou {plan.name} subscription")[:250],
            },
        },
    )
    rzp_plan_id = resp["id"]
    setattr(plan, field_name, rzp_plan_id)
    plan.save(update_fields=[field_name, "updated_at"])
    return rzp_plan_id


def create_razorpay_subscription(plan, billing_cycle: str, notes: dict | None = None) -> dict:
    """
    Create a Razorpay Subscription (autopay) for the given plan and cycle.
    Falls back to simulated subscription in DEBUG mode when Razorpay keys are absent.
    """
    is_yearly = billing_cycle == "yearly"
    amount_inr = float(plan.price_yearly if is_yearly else plan.price_monthly)
    amount_paise = int(round(amount_inr * 100))

    if not is_razorpay_configured():
        sub_id = f"sub_sim_{uuid.uuid4().hex[:14]}"
        return {
            "id": sub_id,
            "subscription_id": sub_id,
            "mode": "subscription",
            "amount": amount_paise,
            "currency": plan.currency or "INR",
            "key_id": "rzp_test_simulated",
            "simulated": True,
        }

    rzp_plan_id = get_or_create_razorpay_plan(plan, billing_cycle)
    resp = _razorpay_request(
        "POST",
        "/subscriptions",
        {
            "plan_id": rzp_plan_id,
            "total_count": 10 if is_yearly else 120,
            "quantity": 1,
            "customer_notify": 1,
            "notes": notes or {},
        },
    )
    return {
        "id": resp["id"],
        "subscription_id": resp["id"],
        "mode": "subscription",
        "amount": amount_paise,
        "currency": plan.currency or "INR",
        "key_id": getattr(settings, "RAZORPAY_KEY_ID", ""),
        "simulated": False,
    }


def cancel_razorpay_subscription(subscription_id: str, cancel_at_cycle_end: bool = True) -> dict:
    """
    Cancel Razorpay autopay for a subscription. With cancel_at_cycle_end=True,
    no future charges occur while the user keeps access until period end.
    """
    if (
        not is_razorpay_configured()
        or not subscription_id
        or str(subscription_id).startswith("sub_sim_")
    ):
        return {"id": subscription_id, "status": "cancelled", "simulated": True}

    return _razorpay_request(
        "POST",
        f"/subscriptions/{subscription_id}/cancel",
        {"cancel_at_cycle_end": 1 if cancel_at_cycle_end else 0},
    )


def refund_razorpay_payment(payment_id: str, amount_inr: float | None = None, notes: dict | None = None) -> dict:
    """
    Issue a full (or partial) refund via Razorpay Refunds API.
    """
    if not is_razorpay_configured() or not payment_id or str(payment_id).startswith("pay_sim_"):
        return {"id": f"rfnd_sim_{uuid.uuid4().hex[:10]}", "status": "processed", "simulated": True}

    payload: dict = {}
    if amount_inr is not None:
        payload["amount"] = int(round(float(amount_inr) * 100))
    if notes:
        payload["notes"] = notes
    return _razorpay_request("POST", f"/payments/{payment_id}/refund", payload)


def verify_razorpay_webhook_signature(body_bytes: bytes, signature: str) -> bool:
    webhook_secret = getattr(settings, "RAZORPAY_WEBHOOK_SECRET", "")
    if not webhook_secret:
        return False
    expected = hmac.new(
        webhook_secret.encode("utf-8"),
        body_bytes,
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(expected, signature or "")


def fetch_razorpay_payment_method(payment_id: str) -> str:
    if not is_razorpay_configured() or not payment_id or str(payment_id).startswith("pay_sim_"):
        return "UPI"
    try:
        info = _razorpay_request("GET", f"/payments/{payment_id}")
        method = (info.get("method") or "").lower()
        if method == "upi":
            vpa = info.get("vpa")
            return f"UPI ({vpa})" if vpa else "UPI"
        if method == "card":
            card = info.get("card") or {}
            last4 = card.get("last4")
            network = card.get("network") or "Card"
            return f"{network} •••• {last4}" if last4 else "Card"
        if method == "netbanking":
            bank = info.get("bank")
            return f"NetBanking ({bank})" if bank else "NetBanking"
        return method.title() or "Razorpay"
    except Exception:
        return "Razorpay"
