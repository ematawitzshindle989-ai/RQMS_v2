import unittest

from itsdangerous import URLSafeTimedSerializer

from config import secret_key_problem
from rqms import create_app, db
from tests.base import PASSWORDS, RqmsTestCase


class SecretKeyTests(unittest.TestCase):
    def test_published_or_short_keys_are_refused(self):
        self.assertIsNotNone(secret_key_problem("rqms-dev-secret-change-in-production"))
        self.assertIsNotNone(secret_key_problem("change-this-secret-key-for-capstone"))
        self.assertIsNotNone(secret_key_problem("short"))
        self.assertIsNone(secret_key_problem("x" * 64))

    def test_app_will_not_start_with_default_key(self):
        with self.assertRaises(RuntimeError):
            create_app({"SECRET_KEY": "rqms-dev-secret-change-in-production", "START_SMS_WORKER": False})


class LoginTests(RqmsTestCase):
    def test_login_without_csrf_token_is_rejected(self):
        client = self.app.test_client()
        response = client.post("/api/login", json={"username": "staff", "password": PASSWORDS["staff"]})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["code"], "csrf_failed")

    def test_state_changing_api_needs_csrf_even_when_logged_in(self):
        client = self.client("staff")
        response = client.post("/api/rooms/1/call-next", data="x=1", content_type="application/x-www-form-urlencoded")
        self.assertEqual(response.status_code, 400)

    def test_wrong_password_and_unknown_user_give_the_same_message(self):
        client = self.client()
        a = self.post(client, "/api/login", {"username": "staff", "password": "nope"}).get_json()
        b = self.post(client, "/api/login", {"username": "ghost", "password": "nope"}).get_json()
        self.assertEqual(a["message"], b["message"])

    def test_account_locks_after_five_failures(self):
        client = self.client()
        for _ in range(5):
            self.post(client, "/api/login", {"username": "staff", "password": "wrong"})
        response = self.post(client, "/api/login", {"username": "staff", "password": PASSWORDS["staff"]})
        self.assertEqual(response.status_code, 401)
        self.assertIn("Too many failed attempts", response.get_json()["message"])
        events = [row["event_type"] for row in db.query("SELECT event_type FROM auth_events")]
        self.assertIn("Account Locked", events)
        self.advance(16)
        self.assertEqual(self.post(client, "/api/login", {"username": "staff", "password": PASSWORDS["staff"]}).status_code, 200)

    def test_forged_cookie_signed_with_old_default_key_is_ignored(self):
        serializer = URLSafeTimedSerializer(
            "rqms-dev-secret-change-in-production", salt="cookie-session",
            signer_kwargs={"key_derivation": "hmac", "digest_method": __import__("hashlib").sha1},
        )
        forged = serializer.dumps({"uid": 1, "sv": 1, "csrf": "x"})
        client = self.app.test_client()
        client.set_cookie("rqms_session", forged)
        self.assertEqual(client.get("/api/admin/accounts").status_code, 401)

    def test_new_account_must_change_password_first(self):
        with db.transaction() as cur:
            cur.execute("UPDATE users SET must_change_password = 1 WHERE username = 'staff'")
        client = self.client("staff")
        blocked = client.get("/api/queue")
        self.assertEqual(blocked.status_code, 403)
        self.assertEqual(blocked.get_json()["code"], "password_change_required")
        self.assertEqual(client.get("/dashboard").status_code, 302)
        weak = self.post(client, "/api/account/password", {"currentPassword": PASSWORDS["staff"], "newPassword": "short"})
        self.assertEqual(weak.status_code, 400)
        done = self.post(client, "/api/account/password", {"currentPassword": PASSWORDS["staff"], "newPassword": "BetterPass9"})
        self.assertEqual(done.status_code, 200, done.get_json())
        self.assertEqual(client.get("/api/queue").status_code, 200)

    def test_password_reset_by_admin_ends_existing_sessions(self):
        staff_client = self.client("staff")
        self.assertEqual(staff_client.get("/api/queue").status_code, 200)
        admin_client = self.client("admin")
        reset = self.post(admin_client, "/api/admin/accounts/2/password", {"password": "TempPass77"})
        self.assertEqual(reset.status_code, 200, reset.get_json())
        self.assertEqual(staff_client.get("/api/queue").status_code, 401)

    def test_deactivation_ends_existing_sessions(self):
        staff_client = self.client("staff")
        admin_client = self.client("admin")
        self.post(admin_client, "/api/admin/accounts/2/status", {"isActive": False})
        self.assertEqual(staff_client.get("/api/queue").status_code, 401)

    def test_idle_session_expires(self):
        client = self.client("staff")
        with client.session_transaction() as sess:
            sess["seen"] = sess["seen"] - 31 * 60
        response = client.get("/api/queue")
        self.assertEqual(response.status_code, 401)
        self.assertIn("inactivity", response.get_json()["message"])

    def test_staff_cannot_use_admin_api_or_page(self):
        client = self.client("staff")
        self.assertEqual(client.get("/api/admin/accounts").status_code, 403)
        self.assertEqual(client.get("/admin").status_code, 403)

    def test_admin_accounts_cannot_be_changed_through_staff_endpoints(self):
        client = self.client("admin")
        self.assertEqual(self.post(client, "/api/admin/accounts/1", method="delete").status_code, 403)

    def test_security_headers_and_cookie_flags(self):
        client = self.app.test_client()
        response = client.get("/")
        self.assertIn("default-src 'self'", response.headers["Content-Security-Policy"])
        self.assertEqual(response.headers["X-Frame-Options"], "DENY")
        login = self.client()
        reply = self.post(login, "/api/login", {"username": "staff", "password": PASSWORDS["staff"]})
        cookie = reply.headers["Set-Cookie"]
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Lax", cookie)


class PublicEndpointTests(RqmsTestCase):
    def test_only_login_page_display_and_display_api_are_public(self):
        client = self.app.test_client()
        self.assertEqual(client.get("/").status_code, 200)
        self.assertEqual(client.get("/display").status_code, 200)
        self.assertEqual(client.get("/api/display").status_code, 200)
        for url in ("/api/queue", "/api/health", "/api/results", "/api/visits", "/api/reports/daily"):
            self.assertEqual(client.get(url).status_code, 401, url)
        for url in ("/dashboard", "/patients", "/results", "/analytics", "/print/ticket/1"):
            self.assertEqual(client.get(url).status_code, 302, url)


if __name__ == "__main__":
    unittest.main()
