"""Subscription, 14-day free trial, and entitlement helpers for Chilan."""

from __future__ import annotations

import hashlib
import math
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import HTTPException

from config.env import get_env, get_env_bool

TRIAL_DAYS = 14
ANNUAL_PLAN_CODE = "annual_12_usd"
ANNUAL_PRICE_DISPLAY = "$12 / year"
PAID_SUBSCRIPTION_STATUSES = frozenset({"active", "trialing"})

CURRENCY_CATALOG = (
    {
        "currency": "USD",
        "env_key": "STRIPE_PRICE_ID_USD",
        "plan_code": "annual_usd",
        "symbol": "$",
        "amount": 12,
        "amount_label": "$12",
        "display": "$12 / year",
        "monthly_equiv": "$1 / month",
    },
    {
        "currency": "EUR",
        "env_key": "STRIPE_PRICE_ID_EUR",
        "plan_code": "annual_eur",
        "symbol": "€",
        "amount": 12,
        "amount_label": "€12",
        "display": "€12 / year",
        "monthly_equiv": "€1 / month",
    },
    {
        "currency": "GBP",
        "env_key": "STRIPE_PRICE_ID_GBP",
        "plan_code": "annual_gbp",
        "symbol": "£",
        "amount": 10,
        "amount_label": "£10",
        "display": "£10 / year",
        "monthly_equiv": "£0.83 / month",
    },
)
_CURRENCY_BY_CODE = {item["currency"]: item for item in CURRENCY_CATALOG}
_CURRENCY_BY_PLAN_CODE = {item["plan_code"]: item["currency"] for item in CURRENCY_CATALOG}
_CURRENCY_BY_PLAN_CODE[ANNUAL_PLAN_CODE] = "USD"


def get_default_billing_currency() -> str:
    raw = str(get_env("BILLING_DEFAULT_CURRENCY", default="EUR") or "EUR").strip().upper()
    return raw if raw in _CURRENCY_BY_CODE else "EUR"


def get_configured_price_id(currency: str) -> str:
    code = str(currency or "").strip().upper()
    entry = _CURRENCY_BY_CODE.get(code)
    if not entry:
        return ""
    explicit = get_env(entry["env_key"], default="")
    if explicit:
        return explicit
    # Backward compatibility: STRIPE_PRICE_ID_ANNUAL maps to BILLING_DEFAULT_CURRENCY.
    if code == get_default_billing_currency():
        return get_env("STRIPE_PRICE_ID_ANNUAL", default="")
    return ""


def get_available_price_options(*, include_price_id: bool = False) -> list[dict[str, Any]]:
    """Return configured currency options; falls back to USD/EUR previews when unconfigured."""
    configured: list[dict[str, Any]] = []
    for entry in CURRENCY_CATALOG:
        price_id = get_configured_price_id(entry["currency"])
        if price_id:
            item = {
                "currency": entry["currency"],
                "plan_code": entry["plan_code"],
                "symbol": entry["symbol"],
                "amount": entry["amount"],
                "amount_label": entry["amount_label"],
                "display": entry["display"],
                "monthly_equiv": entry["monthly_equiv"],
                "configured": True,
            }
            if include_price_id:
                item["price_id"] = price_id
            configured.append(item)

    if configured:
        return configured

    # No Stripe prices configured yet (e.g. local preview before keys are set): expose USD & EUR preview.
    preview_codes = (get_default_billing_currency(), "USD", "EUR")
    seen: set[str] = set()
    previews: list[dict[str, Any]] = []
    for code in preview_codes:
        if code in seen or code not in _CURRENCY_BY_CODE:
            continue
        seen.add(code)
        entry = _CURRENCY_BY_CODE[code]
        item = {
            "currency": entry["currency"],
            "plan_code": entry["plan_code"],
            "symbol": entry["symbol"],
            "amount": entry["amount"],
            "amount_label": entry["amount_label"],
            "display": entry["display"],
            "monthly_equiv": entry["monthly_equiv"],
            "configured": False,
        }
        if include_price_id:
            item["price_id"] = ""
        previews.append(item)
    return previews


def resolve_price_option(currency: str | None = None, *, require_configured: bool = False) -> dict[str, Any]:
    options = get_available_price_options(include_price_id=True)
    requested = str(currency or "").strip().upper()
    if requested:
        for opt in options:
            if opt["currency"] == requested:
                return opt
        if require_configured:
            raise HTTPException(
                status_code=400,
                detail=f"Currency {requested!r} is not enabled for billing.",
            )

    default_code = get_default_billing_currency()
    for opt in options:
        if opt["currency"] == default_code:
            return opt
    return options[0]


def get_billing_plans_payload() -> dict[str, Any]:
    options = get_available_price_options(include_price_id=False)
    default_option = resolve_price_option(None, require_configured=False)
    return {
        "default_currency": default_option["currency"],
        "billing_configured": _is_stripe_configured(),
        "adaptive_pricing_enabled": get_env_bool("STRIPE_ADAPTIVE_PRICING_ENABLED", default=True),
        "trial_days": TRIAL_DAYS,
        "plans": options,
    }


def _currency_for_plan_code(plan_code: str | None) -> str:
    code = str(plan_code or "").strip().lower()
    if code in _CURRENCY_BY_PLAN_CODE:
        return _CURRENCY_BY_PLAN_CODE[code]
    return get_default_billing_currency()


def is_billing_enforcement_enabled() -> bool:
    """Allow emergency bypass via APP_BILLING_ENFORCED=false (enabled by default)."""
    return get_env_bool("APP_BILLING_ENFORCED", default=True)


def normalize_email(email: str | None) -> str:
    return str(email or "").strip().lower()


def hash_email(email: str | None) -> str:
    normalized = normalize_email(email)
    secret = get_env(
        "BILLING_EMAIL_HASH_SECRET",
        "SECURITY_JWT_SECRET",
        "JWT_SECRET_KEY",
        default="chilan-trial-salt",
    )
    digest = hashlib.sha256(f"{secret}:{normalized}".encode("utf-8")).hexdigest()
    return digest


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _to_utc(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            value = datetime.fromisoformat(text)
        except ValueError:
            return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)
    return None


def _iso_or_none(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _is_stripe_configured() -> bool:
    if not get_env("STRIPE_SECRET_KEY"):
        return False
    return any(get_configured_price_id(entry["currency"]) for entry in CURRENCY_CATALOG)


def ensure_billing_schema(cur) -> None:
    """Create billing tables and grant existing users a 14-day grace trial once."""
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS user_subscriptions (
            user_id UUID PRIMARY KEY REFERENCES users(user_id) ON DELETE CASCADE,
            provider TEXT,
            provider_customer_id TEXT,
            provider_subscription_id TEXT,
            status TEXT NOT NULL DEFAULT 'trialing',
            plan_code TEXT NOT NULL DEFAULT 'annual_12_usd',
            trial_ends_at TIMESTAMPTZ NOT NULL,
            current_period_end TIMESTAMPTZ,
            cancel_at_period_end BOOLEAN NOT NULL DEFAULT FALSE,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
            created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        """
    )
    cur.execute(
        """
        CREATE INDEX IF NOT EXISTS user_subscriptions_customer_idx
        ON user_subscriptions (provider_customer_id);
        """
    )
    cur.execute(
        """
        CREATE INDEX IF NOT EXISTS user_subscriptions_sub_idx
        ON user_subscriptions (provider_subscription_id);
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS trial_redemptions (
            email_hash TEXT PRIMARY KEY,
            redeemed_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
            trial_ends_at TIMESTAMPTZ NOT NULL
        );
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS billing_events (
            event_id TEXT PRIMARY KEY,
            provider TEXT NOT NULL,
            event_type TEXT NOT NULL,
            processed_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        """
    )
    # Existing users get a 14-day grace period starting from migration run time.
    cur.execute(
        """
        INSERT INTO user_subscriptions (user_id, status, plan_code, trial_ends_at)
        SELECT u.user_id, 'trialing', %s, CURRENT_TIMESTAMP + (%s * INTERVAL '1 day')
        FROM users u
        WHERE NOT EXISTS (
            SELECT 1 FROM user_subscriptions s WHERE s.user_id = u.user_id
        );
        """,
        (ANNUAL_PLAN_CODE, TRIAL_DAYS),
    )


def grant_initial_trial(cur, *, user_id: str, email: str) -> None:
    """Assign a 14-day trial unless the email hash has already redeemed one."""
    email_digest = hash_email(email)
    cur.execute(
        "SELECT trial_ends_at FROM trial_redemptions WHERE email_hash = %s",
        (email_digest,),
    )
    redemption = cur.fetchone()
    if redemption:
        existing_trial_end = redemption["trial_ends_at"] if isinstance(redemption, dict) else redemption[0]
        cur.execute(
            """
            INSERT INTO user_subscriptions (user_id, status, plan_code, trial_ends_at)
            VALUES (%s::uuid, 'trialing', %s, %s)
            ON CONFLICT (user_id) DO NOTHING;
            """,
            (user_id, ANNUAL_PLAN_CODE, existing_trial_end),
        )
        return

    new_trial_end = _utcnow() + timedelta(days=TRIAL_DAYS)
    cur.execute(
        """
        INSERT INTO trial_redemptions (email_hash, trial_ends_at)
        VALUES (%s, %s)
        ON CONFLICT (email_hash) DO NOTHING;
        """,
        (email_digest, new_trial_end),
    )
    cur.execute(
        """
        INSERT INTO user_subscriptions (user_id, status, plan_code, trial_ends_at)
        VALUES (%s::uuid, 'trialing', %s, %s)
        ON CONFLICT (user_id) DO NOTHING;
        """,
        (user_id, ANNUAL_PLAN_CODE, new_trial_end),
    )


def record_trial_redemption_before_delete(cur, *, user_id: str, email: str) -> None:
    """Persist trial expiry before deleting a user row so delete+re-signup cannot reset trial."""
    email_digest = hash_email(email)
    cur.execute(
        "SELECT trial_ends_at FROM user_subscriptions WHERE user_id::text = %s",
        (user_id,),
    )
    sub_row = cur.fetchone()
    if sub_row:
        trial_end = sub_row["trial_ends_at"] if isinstance(sub_row, dict) else sub_row[0]
    else:
        trial_end = _utcnow()

    cur.execute(
        """
        INSERT INTO trial_redemptions (email_hash, trial_ends_at)
        VALUES (%s, %s)
        ON CONFLICT (email_hash)
        DO UPDATE SET trial_ends_at = LEAST(trial_redemptions.trial_ends_at, EXCLUDED.trial_ends_at);
        """,
        (email_digest, trial_end),
    )


def _row_to_dict(row: Any) -> dict[str, Any] | None:
    if row is None:
        return None
    if isinstance(row, dict):
        return row
    keys = (
        "user_id",
        "provider",
        "provider_customer_id",
        "provider_subscription_id",
        "status",
        "plan_code",
        "trial_ends_at",
        "current_period_end",
        "cancel_at_period_end",
    )
    return {key: row[idx] if idx < len(row) else None for idx, key in enumerate(keys)}


def evaluate_access_snapshot(row: Any, *, now: datetime | None = None) -> dict[str, Any]:
    current_time = now or _utcnow()
    data = _row_to_dict(row) or {}

    status = str(data.get("status") or "none").strip().lower()
    provider_subscription_id = data.get("provider_subscription_id")
    provider_customer_id = data.get("provider_customer_id")
    trial_ends_at = _to_utc(data.get("trial_ends_at"))
    current_period_end = _to_utc(data.get("current_period_end"))
    cancel_at_period_end = bool(data.get("cancel_at_period_end", False))

    is_subscribed = bool(
        provider_subscription_id
        and status in PAID_SUBSCRIPTION_STATUSES
        and (current_period_end is None or current_period_end > current_time)
    )
    is_trial_active = bool(
        not is_subscribed
        and trial_ends_at is not None
        and trial_ends_at > current_time
    )

    if is_subscribed:
        access_state = "subscribed"
        has_access = True
    elif is_trial_active:
        access_state = "trialing"
        has_access = True
    else:
        access_state = "expired"
        has_access = False

    trial_days_remaining = 0
    if trial_ends_at is not None and trial_ends_at > current_time:
        seconds_left = (trial_ends_at - current_time).total_seconds()
        trial_days_remaining = max(1, int(math.ceil(seconds_left / 86400)))

    access_expires_at = current_period_end if is_subscribed else (trial_ends_at if is_trial_active else None)
    remaining_seconds = 0
    if access_expires_at is not None and access_expires_at > current_time:
        remaining_seconds = max(0, int((access_expires_at - current_time).total_seconds()))
    subscription_days_remaining = 0
    if is_subscribed and current_period_end is not None and current_period_end > current_time:
        subscription_days_remaining = max(
            1, int(math.ceil((current_period_end - current_time).total_seconds() / 86400))
        )

    plan_code = str(data.get("plan_code") or "")
    has_explicit_currency = plan_code in _CURRENCY_BY_PLAN_CODE and bool(data.get("provider_subscription_id"))
    currency = _currency_for_plan_code(plan_code) if has_explicit_currency else resolve_price_option(None)["currency"]
    price_meta = _CURRENCY_BY_CODE.get(currency, CURRENCY_CATALOG[0])

    return {
        "has_access": has_access,
        "access_state": access_state,
        "is_subscribed": is_subscribed,
        "is_trial_active": is_trial_active,
        "subscription_status": status,
        "plan_code": plan_code or price_meta["plan_code"],
        "currency": currency,
        "amount_label": price_meta["amount_label"],
        "price_display": price_meta["display"],
        "monthly_equiv": price_meta["monthly_equiv"],
        "default_currency": resolve_price_option(None)["currency"],
        "available_currencies": [opt["currency"] for opt in get_available_price_options(include_price_id=False)],
        "trial_ends_at": _iso_or_none(trial_ends_at),
        "trial_days_remaining": trial_days_remaining,
        "subscription_days_remaining": subscription_days_remaining,
        "access_expires_at": _iso_or_none(access_expires_at),
        "remaining_seconds": remaining_seconds,
        "current_period_end": _iso_or_none(current_period_end),
        "cancel_at_period_end": cancel_at_period_end,
        "has_customer": bool(provider_customer_id),
        "billing_configured": _is_stripe_configured(),
        "billing_enforced": is_billing_enforcement_enabled(),
    }


def get_user_access_snapshot(cur, *, user_id: str) -> dict[str, Any]:
    cur.execute(
        """
        SELECT user_id, provider, provider_customer_id, provider_subscription_id,
               status, plan_code, trial_ends_at, current_period_end, cancel_at_period_end
        FROM user_subscriptions
        WHERE user_id::text = %s
        """,
        (user_id,),
    )
    row = cur.fetchone()
    if row is not None:
        return evaluate_access_snapshot(row)

    # Fallback if a user predates subscription backfill: treat as created_at + 14d
    cur.execute(
        "SELECT created_at FROM users WHERE user_id::text = %s",
        (user_id,),
    )
    user_row = cur.fetchone()
    if user_row is not None:
        created_at = user_row["created_at"] if isinstance(user_row, dict) else user_row[0]
        created_dt = _to_utc(created_at)
        if created_dt is not None:
            return evaluate_access_snapshot(
                {
                    "status": "trialing",
                    "plan_code": ANNUAL_PLAN_CODE,
                    "trial_ends_at": created_dt + timedelta(days=TRIAL_DAYS),
                }
            )

    return evaluate_access_snapshot(None)


def assert_active_study_access(cur, *, user_id: str) -> dict[str, Any]:
    snapshot = get_user_access_snapshot(cur, user_id=user_id)
    if not is_billing_enforcement_enabled():
        return snapshot
    if not snapshot["has_access"]:
        raise HTTPException(
            status_code=402,
            detail={
                "code": "SUBSCRIPTION_REQUIRED",
                "message": f"Your 14-day free trial has ended. Subscribe for {snapshot['price_display']} to continue practicing.",
                "trial_ends_at": snapshot["trial_ends_at"],
                "price_display": snapshot["price_display"],
                "currency": snapshot["currency"],
            },
        )
    return snapshot
