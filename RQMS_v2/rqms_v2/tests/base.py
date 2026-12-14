import os
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta

from rqms import clock, create_app, db, queue
from rqms.security import hash_password
from tests.sqlite_backend import SQLiteBackend

FIXED_NOW = datetime(2026, 11, 24, 9, 0, 0)

PASSWORDS = {"admin": "AdminPass1", "staff": "StaffPass1", "nurse": "NursePass1"}


class RqmsTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="rqms-test-")
        self.backend = SQLiteBackend(os.path.join(self.tmp, "rqms.db"))
        db.set_backend(self.backend)
        clock.freeze(FIXED_NOW)
        self.app = create_app({"TESTING": True, "SECRET_KEY": "k" * 48, "START_SMS_WORKER": False})
        with db.transaction() as cur:
            for user_id, username, name, role in (
                (1, "admin", "Maria Santos", "Admin"),
                (2, "staff", "Juan Dela Cruz", "Staff"),
                (3, "nurse", "Liza Reyes", "Staff"),
            ):
                cur.execute(
                    """
                    INSERT INTO users (user_id, username, password_hash, full_name, role, is_active,
                                       must_change_password, session_version, created_at, updated_at)
                    VALUES (%s, %s, %s, %s, %s, 1, 0, 1, %s, %s)
                    """,
                    (user_id, username, hash_password(PASSWORDS[username]), name, role, FIXED_NOW, FIXED_NOW),
                )
        self.admin = {"userId": 1, "username": "admin", "fullName": "Maria Santos"}
        self.staff = {"userId": 2, "username": "staff", "fullName": "Juan Dela Cruz"}

    def tearDown(self):
        clock.freeze(None)
        db.set_backend(None)
        shutil.rmtree(self.tmp, ignore_errors=True)

    # --- helpers ---------------------------------------------------------------
    def advance(self, minutes):
        clock.freeze(clock.now() + timedelta(minutes=minutes))

    def client(self, username=None):
        client = self.app.test_client()
        with client.session_transaction() as sess:
            sess["csrf"] = "csrf-test-token"
        client.csrf = "csrf-test-token"
        if username:
            response = client.post(
                "/api/login",
                json={"username": username, "password": PASSWORDS[username]},
                headers={"X-CSRF-Token": client.csrf},
            )
            self.assertEqual(response.status_code, 200, response.get_json())
            client.csrf = response.get_json()["csrfToken"]
        return client

    def post(self, client, url, payload=None, method="post"):
        return getattr(client, method)(url, json=payload if payload is not None else {}, headers={"X-CSRF-Token": client.csrf})

    def register(self, name, room_id=1, service_id=1, priority="Regular", reason=None, mobile=None, sms=False):
        return queue.register(
            {
                "patientName": name,
                "hospitalNo": None,
                "birthDate": None,
                "mobileNo": mobile,
                "smsOptIn": sms,
                "serviceId": service_id,
                "roomId": room_id,
                "priority": priority,
                "priorityReason": reason or ("Senior citizen" if priority == "Priority" else None),
            },
            self.staff,
        )

    def outbox(self, message_type=None):
        sql = "SELECT * FROM sms_outbox"
        params = []
        if message_type:
            sql += " WHERE message_type = %s"
            params.append(message_type)
        return db.query(sql + " ORDER BY sms_id", params)
