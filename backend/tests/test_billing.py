import hashlib
import hmac
import json
import os
import time
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

from .test_helpers import FakeConnection, SmokeTestCaseMixin, init_flow_service, main, study
from database.utils import create_access_token
from services.billing import billing_service
from services.billing.stripe_client import verify_stripe_webhook_signature

USER_ID = "11111111-1111-1111-1111-111111111111"


def auth_headers(user_id=USER_ID):
    return {"Authorization": f"Bearer {create_access_token({'sub': user_id})}"}


def sign_stripe_payload(payload: bytes, secret: str, timestamp: int | None = None) -> str:
    ts = int(time.time()) if timestamp is None else timestamp
    signed = f"{ts}.".encode("utf-8") + payload
    sig = hmac.new(secret.encode("utf-8"), signed, hashlib.sha256).hexdigest()
    return f"t={ts},v1={sig}"


class BillingTests(SmokeTestCaseMixin, unittest.TestCase):
    def test_evaluate_access_snapshot_states(self):
        now = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)

        trialing = billing_service.evaluate_access_snapshot(
            {
                "status": "trialing",
                "trial_ends_at": now + timedelta(days=5),
            },
            now=now,
        )
        self.assertTrue(trialing["has_access"])
        self.assertEqual(trialing["access_state"], "trialing")
        self.assertEqual(trialing["trial_days_remaining"], 5)

        expired = billing_service.evaluate_access_snapshot(
            {
                "status": "trialing",
                "trial_ends_at": now - timedelta(minutes=1),
            },
            now=now,
        )
        self.assertFalse(expired["has_access"])
        self.assertEqual(expired["access_state"], "expired")
        self.assertEqual(expired["trial_days_remaining"], 0)

        subscribed = billing_service.evaluate_access_snapshot(
            {
                "provider_subscription_id": "sub_123",
                "provider_customer_id": "cus_123",
                "status": "active",
                "trial_ends_at": now - timedelta(days=30),
                "current_period_end": now + timedelta(days=300),
            },
            now=now,
        )
        self.assertTrue(subscribed["has_access"])
        self.assertEqual(subscribed["access_state"], "subscribed")
        self.assertTrue(subscribed["is_subscribed"])
        self.assertEqual(subscribed["subscription_days_remaining"], 300)
        self.assertGreater(subscribed["remaining_seconds"], 299 * 86400)
        self.assertIsNotNone(subscribed["access_expires_at"])

    def test_extract_subscription_period_end_supports_stripe_items_period(self):
        from routers.billing import _extract_invoice_subscription_id, _extract_subscription_period_end

        basil_sub = {
            "id": "sub_123",
            "status": "active",
            "current_period_end": None,
            "items": {"data": [{"current_period_end": 1829508282}]},
        }
        dt = _extract_subscription_period_end(basil_sub)
        self.assertIsNotNone(dt)
        self.assertEqual(int(dt.timestamp()), 1829508282)

        nested_invoice = {
            "parent": {"subscription_details": {"subscription": "sub_nested_1"}},
        }
        self.assertEqual(_extract_invoice_subscription_id(nested_invoice), "sub_nested_1")

    def test_extract_subscription_cancels_at_period_end_supports_cancel_at(self):
        from routers.billing import _extract_subscription_cancels_at_period_end

        self.assertTrue(
            _extract_subscription_cancels_at_period_end({"cancel_at_period_end": True, "cancel_at": None})
        )
        self.assertTrue(
            _extract_subscription_cancels_at_period_end({"cancel_at_period_end": False, "cancel_at": 1829512862})
        )
        self.assertFalse(
            _extract_subscription_cancels_at_period_end({"cancel_at_period_end": False, "cancel_at": None})
        )

    def test_webhook_subscription_updated_persists_cancel_at_as_canceling(self):
        secret = "whsec_test_123"
        event = {
            "id": "evt_cancel_at_1",
            "type": "customer.subscription.updated",
            "data": {
                "object": {
                    "id": "sub_flex_1",
                    "customer": "cus_flex_1",
                    "status": "active",
                    "cancel_at_period_end": False,
                    "cancel_at": 1829512862,
                    "items": {"data": [{"current_period_end": 1829512862}]},
                    "metadata": {"user_id": USER_ID, "plan_code": "annual_eur"},
                }
            },
        }
        payload = json.dumps(event).encode("utf-8")

        def handler(query, params):
            if "INSERT INTO billing_events" in query:
                return {"fetchone": ("evt_cancel_at_1",)}
            return {}

        fake_db = FakeConnection(handler)
        main.app.dependency_overrides[main.get_db] = lambda: fake_db
        with patch.dict(os.environ, {"STRIPE_WEBHOOK_SECRET": secret}, clear=False):
            sig = sign_stripe_payload(payload, secret)
            resp = self.client.post(
                "/billing/webhook",
                content=payload,
                headers={"stripe-signature": sig, "content-type": "application/json"},
            )
        self.assertEqual(resp.status_code, 200)
        upsert_params = next(
            params for query, params in fake_db.executed_queries if "INSERT INTO user_subscriptions" in query
        )
        self.assertTrue(upsert_params[-1])

    def test_billing_status_self_heals_missing_period_end(self):
        future_ts = int(time.time()) + 365 * 86400
        calls = {"count": 0}

        def handler(query, params):
            if "SELECT user_id, provider, provider_customer_id" in query:
                calls["count"] += 1
                period_end = None if calls["count"] == 1 else datetime.fromtimestamp(future_ts, tz=timezone.utc)
                return {
                    "fetchone": (
                        USER_ID, "stripe", "cus_1", "sub_1", "active", "annual_eur", None, period_end, False
                    )
                }
            if "SELECT provider_subscription_id, provider_customer_id" in query:
                return {"fetchone": ("sub_1", "cus_1")}
            return {}

        fake_db = FakeConnection(handler)
        main.app.dependency_overrides[main.get_db] = lambda: fake_db

        with patch.dict(
            os.environ,
            {"STRIPE_SECRET_KEY": "sk_test_1", "STRIPE_PRICE_ID_EUR": "price_eur_1"},
            clear=False,
        ), patch(
            "routers.billing.fetch_subscription",
            new=AsyncMock(
                return_value={
                    "id": "sub_1",
                    "customer": "cus_1",
                    "status": "active",
                    "items": {"data": [{"current_period_end": future_ts}]},
                    "cancel_at_period_end": False,
                    "metadata": {"plan_code": "annual_eur"},
                }
            ),
        ):
            resp = self.client.get("/billing/status", headers=auth_headers())

        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertTrue(body["is_subscribed"])
        self.assertIsNotNone(body["current_period_end"])
        self.assertGreater(body["remaining_seconds"], 360 * 86400)
        self.assertTrue(any("INSERT INTO user_subscriptions" in q for q, _ in fake_db.executed_queries))

    def test_verify_stripe_webhook_signature(self):
        payload = b'{"id":"evt_1","type":"invoice.paid"}'
        secret = "whsec_test_secret"
        now_ts = 1700000000

        valid_header = sign_stripe_payload(payload, secret, timestamp=now_ts)
        self.assertTrue(
            verify_stripe_webhook_signature(payload, valid_header, secret, now_timestamp=now_ts)
        )
        self.assertFalse(
            verify_stripe_webhook_signature(payload, valid_header, "wrong_secret", now_timestamp=now_ts)
        )
        stale_header = sign_stripe_payload(payload, secret, timestamp=now_ts - 600)
        self.assertFalse(
            verify_stripe_webhook_signature(payload, stale_header, secret, now_timestamp=now_ts)
        )

    def test_billing_status_requires_auth_and_returns_snapshot(self):
        unauth = self.client.get("/billing/status")
        self.assertEqual(unauth.status_code, 401)

        future_end = datetime.now(timezone.utc) + timedelta(days=10)

        def handler(query, params):
            if "FROM user_subscriptions" in query:
                return {
                    "fetchone": (
                        USER_ID, "stripe", None, None, "trialing", "annual_12_usd", future_end, None, False
                    )
                }
            return {}

        main.app.dependency_overrides[main.get_db] = lambda: FakeConnection(handler)
        resp = self.client.get("/billing/status", headers=auth_headers())
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertTrue(body["has_access"])
        self.assertEqual(body["access_state"], "trialing")
        self.assertEqual(body["price_display"], "€12 / year")
        self.assertEqual(body["currency"], "EUR")

    def test_checkout_returns_503_when_stripe_unconfigured_and_url_when_configured(self):
        def handler(query, params):
            if "FROM users u" in query:
                return {"fetchone": ("learner@example.com", None)}
            return {}

        main.app.dependency_overrides[main.get_db] = lambda: FakeConnection(handler)

        with patch.dict(
            os.environ,
            {
                "STRIPE_SECRET_KEY": "",
                "STRIPE_PRICE_ID_ANNUAL": "",
                "STRIPE_PRICE_ID_USD": "",
                "STRIPE_PRICE_ID_EUR": "",
                "STRIPE_PRICE_ID_GBP": "",
            },
            clear=False,
        ):
            resp = self.client.post("/billing/checkout", headers=auth_headers())
            self.assertEqual(resp.status_code, 503)

        with patch.dict(
            os.environ,
            {
                "STRIPE_SECRET_KEY": "sk_test_123",
                "STRIPE_PRICE_ID_USD": "price_usd_123",
                "STRIPE_PRICE_ID_EUR": "price_eur_456",
                "STRIPE_PRICE_ID_ANNUAL": "",
                "BILLING_DEFAULT_CURRENCY": "EUR",
            },
            clear=False,
        ), patch(
            "routers.billing.create_checkout_session",
            new=AsyncMock(return_value={"id": "cs_1", "url": "https://checkout.stripe.com/c/pay/cs_1"}),
        ) as mock_checkout:
            plans_resp = self.client.get("/billing/plans")
            self.assertEqual(plans_resp.status_code, 200)
            plans_body = plans_resp.json()
            self.assertEqual(plans_body["default_currency"], "EUR")
            self.assertEqual([p["currency"] for p in plans_body["plans"]], ["USD", "EUR"])

            resp = self.client.post("/billing/checkout", json={"currency": "EUR"}, headers=auth_headers())
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.json()["url"], "https://checkout.stripe.com/c/pay/cs_1")
            self.assertEqual(resp.json()["currency"], "EUR")
            self.assertEqual(resp.json()["price_display"], "€12 / year")
            self.assertEqual(mock_checkout.call_args.kwargs["price_id"], "price_eur_456")

            bad_cur = self.client.post("/billing/checkout", json={"currency": "XYZ"}, headers=auth_headers())
            self.assertEqual(bad_cur.status_code, 400)

    def test_billing_plans_preview_when_unconfigured(self):
        with patch.dict(
            os.environ,
            {
                "STRIPE_SECRET_KEY": "",
                "STRIPE_PRICE_ID_ANNUAL": "",
                "STRIPE_PRICE_ID_USD": "",
                "STRIPE_PRICE_ID_EUR": "",
                "STRIPE_PRICE_ID_GBP": "",
                "BILLING_DEFAULT_CURRENCY": "USD",
            },
            clear=False,
        ):
            resp = self.client.get("/billing/plans")
            self.assertEqual(resp.status_code, 200)
            body = resp.json()
            self.assertFalse(body["billing_configured"])
            self.assertTrue(body["adaptive_pricing_enabled"])
            self.assertEqual([p["currency"] for p in body["plans"]], ["USD", "EUR"])

    def test_webhook_rejects_bad_signature_and_handles_checkout_completed_idempotently(self):
        secret = "whsec_test_123"
        event = {
            "id": "evt_test_1",
            "type": "checkout.session.completed",
            "data": {
                "object": {
                    "client_reference_id": USER_ID,
                    "customer": "cus_test_1",
                    "subscription": "sub_test_1",
                }
            },
        }
        payload = json.dumps(event).encode("utf-8")

        def first_handler(query, params):
            if "INSERT INTO billing_events" in query:
                return {"fetchone": ("evt_test_1",)}
            return {}

        fake_db = FakeConnection(first_handler)
        main.app.dependency_overrides[main.get_db] = lambda: fake_db

        with patch.dict(
            os.environ,
            {
                "STRIPE_WEBHOOK_SECRET": secret,
                "STRIPE_SECRET_KEY": "",
                "STRIPE_PRICE_ID_ANNUAL": "",
                "STRIPE_PRICE_ID_USD": "",
                "STRIPE_PRICE_ID_EUR": "",
                "STRIPE_PRICE_ID_GBP": "",
            },
            clear=False,
        ):
            bad = self.client.post(
                "/billing/webhook",
                content=payload,
                headers={"stripe-signature": "t=1,v1=invalid", "content-type": "application/json"},
            )
            self.assertEqual(bad.status_code, 400)

            sig = sign_stripe_payload(payload, secret)
            ok = self.client.post(
                "/billing/webhook",
                content=payload,
                headers={"stripe-signature": sig, "content-type": "application/json"},
            )
            self.assertEqual(ok.status_code, 200)
            self.assertTrue(ok.json()["received"])
            self.assertTrue(any("INSERT INTO user_subscriptions" in q for q, _ in fake_db.executed_queries))

        def duplicate_handler(query, params):
            if "INSERT INTO billing_events" in query:
                return {"fetchone": None}
            return {}

        main.app.dependency_overrides[main.get_db] = lambda: FakeConnection(duplicate_handler)
        with patch.dict(os.environ, {"STRIPE_WEBHOOK_SECRET": secret}):
            sig = sign_stripe_payload(payload, secret)
            dup = self.client.post(
                "/billing/webhook",
                content=payload,
                headers={"stripe-signature": sig, "content-type": "application/json"},
            )
            self.assertEqual(dup.status_code, 200)
            self.assertTrue(dup.json().get("duplicate"))

    def test_hash_email_prefers_billing_secret_then_security_jwt_secret(self):
        with patch.dict(
            os.environ,
            {
                "BILLING_EMAIL_HASH_SECRET": "",
                "SECURITY_JWT_SECRET": "sec_jwt_abc",
                "JWT_SECRET_KEY": "",
            },
            clear=False,
        ):
            digest_jwt = billing_service.hash_email("User@Example.com")
            expected_jwt = hashlib.sha256(b"sec_jwt_abc:user@example.com").hexdigest()
            self.assertEqual(digest_jwt, expected_jwt)

        with patch.dict(
            os.environ,
            {
                "BILLING_EMAIL_HASH_SECRET": "dedicated_billing_salt",
                "SECURITY_JWT_SECRET": "sec_jwt_abc",
                "JWT_SECRET_KEY": "legacy_jwt",
            },
            clear=False,
        ):
            digest_dedicated = billing_service.hash_email("User@Example.com")
            expected_dedicated = hashlib.sha256(b"dedicated_billing_salt:user@example.com").hexdigest()
            self.assertEqual(digest_dedicated, expected_dedicated)

    def test_grant_initial_trial_reuses_existing_redemption_after_account_delete(self):
        expired_ts = datetime.now(timezone.utc) - timedelta(days=2)

        def handler(query, params):
            if "SELECT trial_ends_at FROM trial_redemptions" in query:
                return {"fetchone": (expired_ts,)}
            return {}

        fake_db = FakeConnection(handler)
        cur = fake_db.cursor()
        billing_service.grant_initial_trial(cur, user_id=USER_ID, email="Abuse@Example.com")

        insert_sub = next(
            params for query, params in fake_db.executed_queries if "INSERT INTO user_subscriptions" in query
        )
        self.assertEqual(insert_sub[2], expired_ts)

    def test_expired_trial_returns_402_on_evaluate_and_soft_locks_study_init(self):
        expired_ts = datetime.now(timezone.utc) - timedelta(hours=2)

        def eval_handler(query, params):
            if "FROM user_courses" in query:
                return {"fetchone": (1,)}
            if "FROM user_subscriptions" in query:
                return {
                    "fetchone": {
                        "user_id": USER_ID,
                        "provider": None,
                        "provider_customer_id": None,
                        "provider_subscription_id": None,
                        "status": "trialing",
                        "plan_code": "annual_12_usd",
                        "trial_ends_at": expired_ts,
                        "current_period_end": None,
                        "cancel_at_period_end": False,
                    }
                }
            if "SELECT q.item_id as item_pk" in query:
                return {
                    "fetchone": {
                        "item_pk": 1,
                        "question_id": 1,
                        "course_id": 1,
                        "lesson_id": 101,
                        "question_type": "EN_TO_CN",
                        "original_text": "hello",
                        "standard_answers": ["你好"],
                        "item_metadata": {},
                        "course_category": "EN_TO_CN",
                        "course_target_language": "chinese",
                        "course_support_language": "english",
                        "stability": 0.5,
                        "difficulty": 5.0,
                        "recent_history": [],
                        "state": 0,
                    }
                }
            return {}

        with patch.object(study, "get_connection", return_value=FakeConnection(eval_handler)):
            resp = self.client.post(
                "/study/evaluate",
                json={"item_id": 1, "user_answer": "你好", "input_mode": "text"},
                headers=auth_headers(),
            )
        self.assertEqual(resp.status_code, 402)
        self.assertEqual(resp.json()["detail"]["code"], "SUBSCRIPTION_REQUIRED")

        def init_handler(query, params):
            if "EXISTS (" in query and "is_course_enrolled" in query:
                return {
                    "fetchone": {
                        "course_id": 1,
                        "name": "Course 1",
                        "category": "EN_TO_CN",
                        "target_language": "chinese",
                        "source_language": "english",
                        "is_course_enrolled": True,
                        "last_completed_lesson_id": 0,
                        "viewed_lesson_id": 0,
                        "practice_question_index": 0,
                    }
                }
            if "FROM user_subscriptions" in query:
                return {
                    "fetchone": {
                        "user_id": USER_ID,
                        "provider": None,
                        "provider_customer_id": None,
                        "provider_subscription_id": None,
                        "status": "trialing",
                        "plan_code": "annual_12_usd",
                        "trial_ends_at": expired_ts,
                        "current_period_end": None,
                        "cancel_at_period_end": False,
                    }
                }
            if "SELECT lesson_id, title," in query and "FROM lessons" in query:
                return {
                    "fetchone": {
                        "lesson_id": 101,
                        "title": "Lesson 101",
                        "lesson_metadata": {"title": "Lesson 101", "content_type": "dialogue"},
                        "course_content": {},
                        "teaching_materials": {},
                        "video_plan": {},
                        "video_render_plan": {},
                        "lesson_audio_assets": {},
                        "explanation_video_urls": {},
                        "llm_usage": {},
                    }
                }
            if "SELECT lesson_id" in query and "FROM lessons" in query:
                return {"fetchone": {"lesson_id": 101}}
            return {}

        with patch.object(init_flow_service, "get_connection", return_value=FakeConnection(init_handler)):
            init_resp = self.client.get(
                "/study/init",
                params={"course_id": 1},
                headers=auth_headers(),
            )
        self.assertEqual(init_resp.status_code, 200)
        body = init_resp.json()
        self.assertEqual(body["mode"], "teaching")
        self.assertTrue(body["data"]["capabilities"]["can_view_lesson"])
        self.assertFalse(body["data"]["capabilities"]["can_practice"])
        self.assertEqual(body["data"]["billing_status"]["access_state"], "expired")


if __name__ == "__main__":
    unittest.main()
