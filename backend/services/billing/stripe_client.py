"""Lightweight Stripe REST API client & webhook signature verifier (uses httpx + stdlib)."""

from __future__ import annotations

import hashlib
import hmac
import time
from typing import Any

import httpx

from config.env import get_env, get_env_bool
from services.billing.billing_service import (
    CURRENCY_CATALOG,
    get_configured_price_id,
)

STRIPE_API_BASE = "https://api.stripe.com/v1"


def get_stripe_config() -> dict[str, str]:
    return {
        "secret_key": get_env("STRIPE_SECRET_KEY", default=""),
        "webhook_secret": get_env("STRIPE_WEBHOOK_SECRET", default=""),
        "price_id_annual": get_env("STRIPE_PRICE_ID_ANNUAL", default=""),
        "frontend_url": get_env("APP_FRONTEND_URL", default="https://www.chilanlearning.com").rstrip("/"),
    }


def is_adaptive_pricing_enabled() -> bool:
    return get_env_bool("STRIPE_ADAPTIVE_PRICING_ENABLED", default=True)


def is_stripe_configured() -> bool:
    cfg = get_stripe_config()
    if not cfg["secret_key"]:
        return False
    return any(get_configured_price_id(entry["currency"]) for entry in CURRENCY_CATALOG)


def verify_stripe_webhook_signature(
    payload: bytes,
    signature_header: str,
    webhook_secret: str,
    *,
    tolerance_seconds: int = 300,
    now_timestamp: int | None = None,
) -> bool:
    """Verify Stripe-Signature header using HMAC-SHA256 with replay protection."""
    if not payload or not signature_header or not webhook_secret:
        return False

    timestamp_str = ""
    signatures: list[str] = []
    for part in signature_header.split(","):
        key, sep, value = part.strip().partition("=")
        if not sep:
            continue
        if key == "t":
            timestamp_str = value.strip()
        elif key == "v1":
            signatures.append(value.strip())

    if not timestamp_str or not signatures:
        return False

    try:
        timestamp = int(timestamp_str)
    except ValueError:
        return False

    current_ts = int(time.time()) if now_timestamp is None else int(now_timestamp)
    if tolerance_seconds > 0 and abs(current_ts - timestamp) > tolerance_seconds:
        return False

    signed_payload = f"{timestamp}.".encode("utf-8") + payload
    expected = hmac.new(
        webhook_secret.encode("utf-8"),
        signed_payload,
        hashlib.sha256,
    ).hexdigest()

    return any(hmac.compare_digest(expected, sig) for sig in signatures)


async def create_checkout_session(
    *,
    user_id: str,
    email: str,
    customer_id: str | None = None,
    price_id: str | None = None,
    currency: str | None = None,
    plan_code: str | None = None,
) -> dict[str, Any]:
    cfg = get_stripe_config()
    resolved_price_id = str(price_id or cfg["price_id_annual"] or "").strip()
    if not cfg["secret_key"] or not resolved_price_id:
        raise RuntimeError(
            "Stripe is not configured. Set STRIPE_SECRET_KEY and a price ID (e.g. STRIPE_PRICE_ID_USD / STRIPE_PRICE_ID_EUR)."
        )

    form_data: dict[str, str] = {
        "mode": "subscription",
        "line_items[0][price]": resolved_price_id,
        "line_items[0][quantity]": "1",
        "client_reference_id": user_id,
        "metadata[user_id]": user_id,
        "subscription_data[metadata][user_id]": user_id,
        "success_url": f"{cfg['frontend_url']}/pricing?checkout=success",
        "cancel_url": f"{cfg['frontend_url']}/pricing?checkout=cancel",
        "allow_promotion_codes": "true",
    }
    if is_adaptive_pricing_enabled():
        form_data["adaptive_pricing[enabled]"] = "true"
    if currency:
        form_data["metadata[currency]"] = currency.upper()
        form_data["subscription_data[metadata][currency]"] = currency.upper()
    if plan_code:
        form_data["metadata[plan_code]"] = plan_code
        form_data["subscription_data[metadata][plan_code]"] = plan_code
    if customer_id:
        form_data["customer"] = customer_id
    elif email:
        form_data["customer_email"] = email

    async with httpx.AsyncClient(timeout=20.0) as client:
        response = await client.post(
            f"{STRIPE_API_BASE}/checkout/sessions",
            data=form_data,
            headers={"Authorization": f"Bearer {cfg['secret_key']}"},
        )
    if response.status_code >= 400:
        raise RuntimeError(f"Stripe Checkout error ({response.status_code}): {response.text}")
    return response.json()


async def create_portal_session(*, customer_id: str) -> dict[str, Any]:
    cfg = get_stripe_config()
    if not cfg["secret_key"]:
        raise RuntimeError("Stripe is not configured. Set STRIPE_SECRET_KEY.")

    form_data = {
        "customer": customer_id,
        "return_url": f"{cfg['frontend_url']}/pricing",
    }
    async with httpx.AsyncClient(timeout=20.0) as client:
        response = await client.post(
            f"{STRIPE_API_BASE}/billing_portal/sessions",
            data=form_data,
            headers={"Authorization": f"Bearer {cfg['secret_key']}"},
        )
    if response.status_code >= 400:
        raise RuntimeError(f"Stripe Portal error ({response.status_code}): {response.text}")
    return response.json()


async def fetch_subscription(subscription_id: str) -> dict[str, Any]:
    cfg = get_stripe_config()
    if not cfg["secret_key"]:
        raise RuntimeError("Stripe is not configured. Set STRIPE_SECRET_KEY.")

    async with httpx.AsyncClient(timeout=20.0) as client:
        response = await client.get(
            f"{STRIPE_API_BASE}/subscriptions/{subscription_id}",
            headers={"Authorization": f"Bearer {cfg['secret_key']}"},
        )
    if response.status_code >= 400:
        raise RuntimeError(f"Stripe subscription fetch error ({response.status_code}): {response.text}")
    return response.json()
