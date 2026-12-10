import os
import unittest
from unittest.mock import patch

from .test_helpers import FakeConnection, SmokeTestCaseMixin, auth, get_password_hash, main
from database.utils import create_access_token


class AuthLoginSmokeTests(SmokeTestCaseMixin, unittest.TestCase):
    def test_auth_login_returns_token_and_user_info(self):
        user_id = "11111111-1111-1111-1111-111111111111"
        password_hash = get_password_hash("Passw0rd!")

        def handler(query, params):
            if "SELECT user_id, username, email, password_hash, is_active FROM users" in query:
                return {
                    "fetchone": (user_id, "Student GPS", "student@example.com", password_hash, True)
                }
            if "FROM login_logs" in query and "status = 'success'" in query:
                return {"fetchall": []}
            return {}

        fake_db = FakeConnection(handler)
        main.app.dependency_overrides[auth.get_db] = lambda: fake_db

        with patch.object(auth, "try_send_unusual_login_email") as send_alert:
            response = self.client.post(
                "/auth/login",
                json={"email": "student@example.com", "password": "Passw0rd!"},
                headers={
                    "x-forwarded-for": "203.0.113.7",
                    "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/138.0 Safari/537.36",
                    "accept-language": "en-US,en;q=0.9",
                },
            )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["status"], "success")
        self.assertEqual(body["email"], "student@example.com")
        self.assertEqual(body["login_provider"], "password")
        self.assertEqual(body["user_id"], user_id)
        self.assertIn("access_token", body)
        self.assertGreaterEqual(fake_db.commit_calls, 1)
        send_alert.assert_not_called()

    def test_auth_login_sends_unusual_login_alert_when_ip_and_device_are_new(self):
        user_id = "11111111-1111-1111-1111-111111111111"
        password_hash = get_password_hash("Passw0rd!")

        def handler(query, params):
            if "SELECT user_id, username, email, password_hash, is_active FROM users" in query:
                return {
                    "fetchone": (user_id, "Student GPS", "student@example.com", password_hash, True)
                }
            if "FROM login_logs" in query and "status = 'success'" in query:
                return {
                    "fetchall": [
                        {
                            "ip_address": "198.51.100.3",
                            "device_info": "macOS · Safari",
                            "user_agent": "Mozilla/5.0 Safari/605.1.15",
                            "login_provider": "password",
                            "login_time": None,
                        }
                    ]
                }
            return {}

        fake_db = FakeConnection(handler)
        main.app.dependency_overrides[auth.get_db] = lambda: fake_db

        with patch.object(auth, "try_send_unusual_login_email") as send_alert:
            response = self.client.post(
                "/auth/login",
                json={"email": "student@example.com", "password": "Passw0rd!"},
                headers={
                    "x-forwarded-for": "203.0.113.7",
                    "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/138.0 Safari/537.36",
                    "X-Chilan-Interface-Language": "ja",
                    "accept-language": "en-US,en;q=0.9",
                },
            )

        self.assertEqual(response.status_code, 200)
        send_alert.assert_called_once()
        call_args = send_alert.call_args
        self.assertEqual(call_args.args[0], "student@example.com")
        self.assertEqual(call_args.kwargs["provider"], "password")
        self.assertEqual(call_args.kwargs["lang"], "ja")
        self.assertEqual(call_args.kwargs["login_context"]["ip_address"], "203.0.113.7")
        self.assertEqual(call_args.kwargs["login_context"]["device_info"], "Windows · Chrome")

    def test_auth_login_still_succeeds_when_unusual_login_email_send_fails(self):
        user_id = "11111111-1111-1111-1111-111111111111"
        password_hash = get_password_hash("Passw0rd!")

        def handler(query, params):
            if "SELECT user_id, username, email, password_hash, is_active FROM users" in query:
                return {
                    "fetchone": (user_id, "Student GPS", "student@example.com", password_hash, True)
                }
            if "FROM login_logs" in query and "status = 'success'" in query:
                return {
                    "fetchall": [
                        {
                            "ip_address": "198.51.100.3",
                            "device_info": "macOS · Safari",
                            "user_agent": "Mozilla/5.0 Safari/605.1.15",
                            "login_provider": "password",
                            "login_time": None,
                        }
                    ]
                }
            return {}

        fake_db = FakeConnection(handler)
        main.app.dependency_overrides[auth.get_db] = lambda: fake_db

        with patch.object(auth, "send_auth_email", side_effect=RuntimeError("mail down")):
            response = self.client.post(
                "/auth/login",
                json={"email": "student@example.com", "password": "Passw0rd!"},
                headers={
                    "x-forwarded-for": "203.0.113.7",
                    "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/138.0 Safari/537.36",
                    "X-Chilan-Interface-Language": "ja",
                },
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "success")

    def test_auth_signup_rejects_existing_active_account_without_overwriting(self):
        def handler(query, params):
            if "SELECT is_active FROM users WHERE email = %s" in query:
                return {"fetchone": (True,)}
            return {}

        fake_db = FakeConnection(handler)
        main.app.dependency_overrides[auth.get_db] = lambda: fake_db

        with patch.object(auth, "send_auth_email") as send_email:
            response = self.client.post(
                "/auth/signup",
                json={
                    "username": "Attacker",
                    "email": "student@example.com",
                    "password": "NewPassw0rd!",
                },
            )

        self.assertEqual(response.status_code, 409)
        self.assertFalse(any("INSERT INTO users" in query for query, _ in fake_db.executed_queries))
        send_email.assert_not_called()

    def test_auth_signup_inactive_retry_guards_against_active_overwrite(self):
        def handler(query, params):
            if "SELECT is_active FROM users WHERE email = %s" in query:
                return {"fetchone": (False,)}
            if "INSERT INTO users" in query:
                return {"fetchone": ("22222222-2222-2222-2222-222222222222",)}
            return {}

        fake_db = FakeConnection(handler)
        main.app.dependency_overrides[auth.get_db] = lambda: fake_db

        with patch.object(auth, "send_auth_email") as send_email:
            response = self.client.post(
                "/auth/signup",
                json={
                    "username": "Retry User",
                    "email": "pending@example.com",
                    "password": "Passw0rd!",
                },
            )

        self.assertEqual(response.status_code, 200)
        insert_query = next(q for q, _ in fake_db.executed_queries if "INSERT INTO users" in q)
        self.assertIn("WHERE users.is_active = FALSE", insert_query)
        send_email.assert_called_once()

    def test_auth_reset_password_rejects_weak_password(self):
        fake_db = FakeConnection(lambda q, p: {})
        main.app.dependency_overrides[auth.get_db] = lambda: fake_db

        response = self.client.post(
            "/auth/reset-password",
            json={
                "email": "student@example.com",
                "code": "123456",
                "new_password": "123",
            },
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(fake_db.commit_calls, 0)

    def test_auth_profile_requires_jwt_and_rejects_other_user(self):
        owner_id = "11111111-1111-1111-1111-111111111111"
        other_id = "22222222-2222-2222-2222-222222222222"

        def handler(query, params):
            if "SELECT user_id, username, email, password_hash FROM users" in query:
                return {"fetchone": (owner_id, "Student", "student@example.com", "hashed")}
            return {}

        fake_db = FakeConnection(handler)
        main.app.dependency_overrides[auth.get_db] = lambda: fake_db

        no_auth = self.client.get(f"/auth/profile/{owner_id}")
        self.assertEqual(no_auth.status_code, 401)

        other_token = create_access_token({"sub": other_id})
        wrong_user = self.client.get(
            f"/auth/profile/{owner_id}",
            headers={"Authorization": f"Bearer {other_token}"},
        )
        self.assertEqual(wrong_user.status_code, 403)

        owner_token = create_access_token({"sub": owner_id})
        ok_resp = self.client.get(
            f"/auth/profile/{owner_id}",
            headers={"Authorization": f"Bearer {owner_token}"},
        )
        self.assertEqual(ok_resp.status_code, 200)
        self.assertEqual(ok_resp.json()["email"], "student@example.com")

    def test_dev_endpoints_blocked_in_production_and_forwarded_requests(self):
        with patch.dict(os.environ, {"RENDER": "true"}, clear=False):
            os.environ.pop("ENABLE_DEV_ENDPOINTS", None)
            os.environ.pop("APP_ENABLE_DEV_ENDPOINTS", None)
            r1 = self.client.get("/dev/lesson-artifact-options")
            r2 = self.client.get("/study/lesson_preview", params={"course_id": 1, "lesson_id": 101})
        self.assertEqual(r1.status_code, 404)
        self.assertEqual(r2.status_code, 404)

        with patch.dict(os.environ, {"ENABLE_DEV_ENDPOINTS": "false"}, clear=False):
            r3 = self.client.get("/dev/lesson-artifact-options")
        self.assertEqual(r3.status_code, 404)

        r4 = self.client.get(
            "/dev/lesson-artifact-options",
            headers={"x-forwarded-for": "203.0.113.10"},
        )
        self.assertEqual(r4.status_code, 404)

    def test_daily_tasks_and_overview_stats_require_matching_jwt(self):
        owner_id = "11111111-1111-1111-1111-111111111111"
        other_id = "22222222-2222-2222-2222-222222222222"
        other_token = create_access_token({"sub": other_id})
        fake_db = FakeConnection(lambda q, p: {})
        main.app.dependency_overrides[main.get_db] = lambda: fake_db

        for path in (f"/daily_tasks/{owner_id}", f"/overview/stats/{owner_id}"):
            self.assertEqual(self.client.get(path).status_code, 401)
            self.assertEqual(
                self.client.get(path, headers={"Authorization": f"Bearer {other_token}"}).status_code,
                403,
            )
        self.assertEqual(fake_db.executed_queries, [])


if __name__ == "__main__":
    unittest.main()
