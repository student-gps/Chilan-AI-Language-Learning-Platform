"""Billing routes: trial/subscription status, Stripe Checkout, Billing Portal, and webhooks."""

from __future__ import annotations

import json
from datetime import datetime, timezone

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from pydantic import BaseModel

from dependencies.auth import require_current_user_id
from dependencies.db import get_db
from services.billing.billing_service import (
    ANNUAL_PLAN_CODE,
    get_billing_plans_payload,
    get_user_access_snapshot,
    resolve_price_option,
)
from services.billing.stripe_client import (
    create_checkout_session,
    create_portal_session,
    fetch_subscription,
    get_stripe_config,
    is_stripe_configured,
    verify_stripe_webhook_signature,
)

router = APIRouter(prefix="/billing", tags=["Billing"])


class CheckoutRequest(BaseModel):
    currency: str | None = None


def _unix_to_dt(value) -> datetime | None:
    if value is None:
        return None
    try:
        return datetime.fromtimestamp(int(value), tz=timezone.utc)
    except (TypeError, ValueError, OSError):
        return None


def _extract_subscription_period_end(sub_obj: dict | None) -> datetime | None:
    """Support both legacy top-level current_period_end and Stripe 2025-03-31+ items.data[0].current_period_end."""
    if not isinstance(sub_obj, dict):
        return None
    top_level = _unix_to_dt(sub_obj.get("current_period_end"))
    if top_level is not None:
        return top_level
    items = (sub_obj.get("items") or {}).get("data") or []
    for item in items:
        if isinstance(item, dict):
            item_end = _unix_to_dt(item.get("current_period_end"))
            if item_end is not None:
                return item_end
    return None


def _extract_subscription_cancels_at_period_end(sub_obj: dict | None) -> bool:
    """Support both cancel_at_period_end=True and Stripe flexible billing's scheduled cancel_at timestamp."""
    if not isinstance(sub_obj, dict):
        return False
    if bool(sub_obj.get("cancel_at_period_end", False)):
        return True
    return _unix_to_dt(sub_obj.get("cancel_at")) is not None


def _extract_invoice_subscription_id(invoice_obj: dict | None) -> str | None:
    if not isinstance(invoice_obj, dict):
        return None
    sub_id = invoice_obj.get("subscription")
    if sub_id:
        return str(sub_id)
    parent = invoice_obj.get("parent") if isinstance(invoice_obj.get("parent"), dict) else {}
    sub_details = parent.get("subscription_details") if isinstance(parent.get("subscription_details"), dict) else {}
    nested_id = sub_details.get("subscription")
    return str(nested_id) if nested_id else None


def _upsert_subscription_from_stripe(
    cur,
    *,
    user_id: str | None,
    customer_id: str | None,
    subscription_id: str | None,
    status: str,
    current_period_end: datetime | None,
    cancel_at_period_end: bool = False,
    plan_code: str | None = None,
) -> None:
    resolved_user_id = user_id
    if not resolved_user_id and subscription_id:
        cur.execute(
            "SELECT user_id::text FROM user_subscriptions WHERE provider_subscription_id = %s",
            (subscription_id,),
        )
        row = cur.fetchone()
        if row:
            resolved_user_id = row["user_id"] if isinstance(row, dict) else row[0]

    if not resolved_user_id and customer_id:
        cur.execute(
            "SELECT user_id::text FROM user_subscriptions WHERE provider_customer_id = %s",
            (customer_id,),
        )
        row = cur.fetchone()
        if row:
            resolved_user_id = row["user_id"] if isinstance(row, dict) else row[0]

    if not resolved_user_id:
        return

    cur.execute(
        """
        INSERT INTO user_subscriptions (
            user_id, provider, provider_customer_id, provider_subscription_id,
            status, plan_code, trial_ends_at, current_period_end, cancel_at_period_end, updated_at
        )
        VALUES (%s::uuid, 'stripe', %s, %s, %s, %s, CURRENT_TIMESTAMP, %s, %s, CURRENT_TIMESTAMP)
        ON CONFLICT (user_id)
        DO UPDATE SET
            provider = 'stripe',
            provider_customer_id = COALESCE(EXCLUDED.provider_customer_id, user_subscriptions.provider_customer_id),
            provider_subscription_id = COALESCE(EXCLUDED.provider_subscription_id, user_subscriptions.provider_subscription_id),
            status = EXCLUDED.status,
            plan_code = COALESCE(NULLIF(EXCLUDED.plan_code, ''), user_subscriptions.plan_code),
            current_period_end = COALESCE(EXCLUDED.current_period_end, user_subscriptions.current_period_end),
            cancel_at_period_end = EXCLUDED.cancel_at_period_end,
            updated_at = CURRENT_TIMESTAMP;
        """,
        (
            resolved_user_id,
            customer_id,
            subscription_id,
            status,
            plan_code or ANNUAL_PLAN_CODE,
            current_period_end,
            cancel_at_period_end,
        ),
    )


@router.get("/plans")
async def get_billing_plans():
    return get_billing_plans_payload()


@router.get("/status")
async def get_billing_status(
    current_user_id: str = Depends(require_current_user_id),
    db=Depends(get_db),
):
    cur = db.cursor()
    snapshot = get_user_access_snapshot(cur, user_id=current_user_id)

    # Self-heal missing current_period_end for active Stripe subscriptions (e.g. legacy rows written before basil API fix).
    if snapshot.get("is_subscribed") and not snapshot.get("current_period_end") and is_stripe_configured():
        cur.execute(
            "SELECT provider_subscription_id, provider_customer_id FROM user_subscriptions WHERE user_id::text = %s",
            (current_user_id,),
        )
        row = cur.fetchone()
        sub_id = (row["provider_subscription_id"] if isinstance(row, dict) else row[0]) if row else None
        cus_id = (row["provider_customer_id"] if isinstance(row, dict) else row[1]) if row else None
        if sub_id:
            try:
                sub = await fetch_subscription(sub_id)
                period_end = _extract_subscription_period_end(sub)
                if period_end is not None:
                    sub_meta = sub.get("metadata") if isinstance(sub.get("metadata"), dict) else {}
                    _upsert_subscription_from_stripe(
                        cur,
                        user_id=current_user_id,
                        customer_id=cus_id or sub.get("customer"),
                        subscription_id=sub_id,
                        status=str(sub.get("status") or "active").lower(),
                        current_period_end=period_end,
                        cancel_at_period_end=_extract_subscription_cancels_at_period_end(sub),
                        plan_code=sub_meta.get("plan_code"),
                    )
                    db.commit()
                    snapshot = get_user_access_snapshot(cur, user_id=current_user_id)
            except Exception as exc:
                print(f"[billing] Failed to backfill subscription period_end for {sub_id}: {exc}")

    return snapshot


@router.post("/checkout")
async def start_checkout(
    req: CheckoutRequest | None = Body(default=None),
    current_user_id: str = Depends(require_current_user_id),
    db=Depends(get_db),
):
    if not is_stripe_configured():
        raise HTTPException(
            status_code=503,
            detail="Stripe checkout is not configured yet. Set STRIPE_SECRET_KEY and STRIPE_PRICE_ID_USD / STRIPE_PRICE_ID_EUR (or STRIPE_PRICE_ID_ANNUAL).",
        )

    price_option = resolve_price_option(req.currency if req else None, require_configured=True)

    cur = db.cursor()
    cur.execute(
        """
        SELECT u.email, s.provider_customer_id
        FROM users u
        LEFT JOIN user_subscriptions s ON s.user_id = u.user_id
        WHERE u.user_id::text = %s
        """,
        (current_user_id,),
    )
    row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="User not found")
    email = row["email"] if isinstance(row, dict) else row[0]
    customer_id = row["provider_customer_id"] if isinstance(row, dict) else row[1]

    try:
        session = await create_checkout_session(
            user_id=current_user_id,
            email=email or "",
            customer_id=customer_id,
            price_id=price_option["price_id"],
            currency=price_option["currency"],
            plan_code=price_option["plan_code"],
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc))

    return {
        "session_id": session.get("id"),
        "url": session.get("url"),
        "currency": price_option["currency"],
        "price_display": price_option["display"],
    }


@router.post("/portal")
async def open_billing_portal(
    current_user_id: str = Depends(require_current_user_id),
    db=Depends(get_db),
):
    if not is_stripe_configured():
        raise HTTPException(
            status_code=503,
            detail="Stripe billing portal is not configured yet.",
        )

    cur = db.cursor()
    cur.execute(
        "SELECT provider_customer_id FROM user_subscriptions WHERE user_id::text = %s",
        (current_user_id,),
    )
    row = cur.fetchone()
    customer_id = (row["provider_customer_id"] if isinstance(row, dict) else row[0]) if row else None
    if not customer_id:
        raise HTTPException(status_code=400, detail="No Stripe customer found for this account.")

    try:
        portal = await create_portal_session(customer_id=customer_id)
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc))

    return {"url": portal.get("url")}


@router.post("/webhook")
async def stripe_webhook(request: Request, db=Depends(get_db)):
    cfg = get_stripe_config()
    webhook_secret = cfg["webhook_secret"]
    if not webhook_secret:
        raise HTTPException(status_code=503, detail="Stripe webhook secret is not configured.")

    payload = await request.body()
    sig_header = request.headers.get("stripe-signature", "")
    if not verify_stripe_webhook_signature(payload, sig_header, webhook_secret):
        raise HTTPException(status_code=400, detail="Invalid Stripe signature.")

    try:
        event = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise HTTPException(status_code=400, detail="Invalid webhook payload.")

    event_id = str(event.get("id") or "").strip()
    event_type = str(event.get("type") or "").strip()
    obj = (event.get("data") or {}).get("object") or {}
    if not event_id or not event_type:
        raise HTTPException(status_code=400, detail="Missing event id or type.")

    cur = db.cursor()
    cur.execute(
        """
        INSERT INTO billing_events (event_id, provider, event_type)
        VALUES (%s, 'stripe', %s)
        ON CONFLICT (event_id) DO NOTHING
        RETURNING event_id;
        """,
        (event_id, event_type),
    )
    if cur.fetchone() is None:
        return {"received": True, "duplicate": True}

    metadata = obj.get("metadata") if isinstance(obj.get("metadata"), dict) else {}

    if event_type == "checkout.session.completed":
        user_id = obj.get("client_reference_id") or metadata.get("user_id")
        customer_id = obj.get("customer")
        subscription_id = obj.get("subscription")
        plan_code = metadata.get("plan_code")
        period_end = None
        sub_status = "active"
        cancel_at_period_end = False

        if subscription_id and is_stripe_configured():
            try:
                sub = await fetch_subscription(subscription_id)
                sub_status = str(sub.get("status") or "active").lower()
                period_end = _extract_subscription_period_end(sub)
                cancel_at_period_end = _extract_subscription_cancels_at_period_end(sub)
                sub_meta = sub.get("metadata") if isinstance(sub.get("metadata"), dict) else {}
                plan_code = plan_code or sub_meta.get("plan_code")
            except Exception as exc:
                print(f"[billing] Failed to fetch Stripe subscription {subscription_id}: {exc}")

        _upsert_subscription_from_stripe(
            cur,
            user_id=user_id,
            customer_id=customer_id,
            subscription_id=subscription_id,
            status=sub_status,
            current_period_end=period_end,
            cancel_at_period_end=cancel_at_period_end,
            plan_code=plan_code,
        )

    elif event_type in {
        "customer.subscription.created",
        "customer.subscription.updated",
        "customer.subscription.deleted",
    }:
        sub_status = "canceled" if event_type == "customer.subscription.deleted" else str(obj.get("status") or "active").lower()
        _upsert_subscription_from_stripe(
            cur,
            user_id=metadata.get("user_id"),
            customer_id=obj.get("customer"),
            subscription_id=obj.get("id"),
            status=sub_status,
            current_period_end=_extract_subscription_period_end(obj),
            cancel_at_period_end=_extract_subscription_cancels_at_period_end(obj),
            plan_code=metadata.get("plan_code"),
        )

    elif event_type == "invoice.payment_failed":
        _upsert_subscription_from_stripe(
            cur,
            user_id=None,
            customer_id=obj.get("customer"),
            subscription_id=_extract_invoice_subscription_id(obj),
            status="past_due",
            current_period_end=None,
            cancel_at_period_end=False,
        )

    elif event_type == "invoice.paid":
        lines = (obj.get("lines") or {}).get("data") or []
        period_end = None
        if lines and isinstance(lines[0], dict):
            period_end = _unix_to_dt((lines[0].get("period") or {}).get("end"))
        _upsert_subscription_from_stripe(
            cur,
            user_id=None,
            customer_id=obj.get("customer"),
            subscription_id=_extract_invoice_subscription_id(obj),
            status="active",
            current_period_end=period_end,
            cancel_at_period_end=False,
        )

    db.commit()
    return {"received": True}
