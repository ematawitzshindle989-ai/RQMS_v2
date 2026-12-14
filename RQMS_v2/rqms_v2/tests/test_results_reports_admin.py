import unittest
from datetime import date

from rqms import accounts, db, queue, reports, results
from rqms.queue import QueueError
from rqms.validation import ValidationError
from tests.base import RqmsTestCase


class ResultTests(RqmsTestCase):
    def completed_visit(self, **kwargs):
        visit = self.register("Ana Reyes", **kwargs)
        queue.call_next(1, self.staff)
        queue.apply_action(visit["visitId"], "complete", self.staff)
        return visit

    def claim_code(self, visit_id):
        return db.query_one("SELECT claim_code FROM visits WHERE visit_id = %s", (visit_id,))["claim_code"]

    def test_ready_with_notify_queues_one_result_sms(self):
        visit = self.completed_visit(mobile="+639171234567", sms=True)
        outcome = results.mark_ready(visit["visitId"], True, self.staff)
        self.assertEqual(outcome["smsStatus"], "Queued")
        with self.assertRaises(QueueError):
            results.mark_ready(visit["visitId"], True, self.staff)
        results.notify(visit["visitId"], self.staff)
        self.assertEqual(len(self.outbox("Result Ready")), 1)

    def test_notify_without_consent_is_refused(self):
        visit = self.completed_visit()
        results.mark_ready(visit["visitId"], True, self.staff)
        with self.assertRaises(QueueError):
            results.notify(visit["visitId"], self.staff)

    def test_release_requires_matching_claim_code(self):
        visit = self.completed_visit()
        results.mark_ready(visit["visitId"], False, self.staff)
        with self.assertRaises(ValidationError):
            results.release(visit["visitId"], "Ana Reyes", "Claim code", "AAAA-BBBB", None, self.staff)
        code = self.claim_code(visit["visitId"])
        typed = (code[:4] + "-" + code[4:]).lower()
        results.release(visit["visitId"], "Ana Reyes", "Claim code", typed, None, self.staff)
        slip = results.release_slip(visit["visitId"])
        self.assertEqual(slip["status"], "Released")
        self.assertEqual(slip["releasedTo"], "Ana Reyes")

    def test_release_with_valid_id_and_not_before_ready(self):
        visit = self.completed_visit()
        with self.assertRaises(QueueError):
            results.release(visit["visitId"], "Ana Reyes", "Valid ID", None, None, self.staff)
        results.mark_ready(visit["visitId"], False, self.staff)
        results.release(visit["visitId"], "Pedro Reyes", "Valid ID", None, "Son, presented PhilSys ID", self.staff)
        listing = results.list_results()
        self.assertEqual(listing["counts"]["Released"], 1)
        self.assertEqual(listing["results"][0]["releaseVerification"], "Valid ID")

    def test_result_flow_over_the_api(self):
        visit = self.completed_visit()
        client = self.client("staff")
        ready = self.post(client, "/api/results/{}/ready".format(visit["visitId"]), {"notify": False})
        self.assertEqual(ready.status_code, 200, ready.get_json())
        code = self.claim_code(visit["visitId"])
        released = self.post(
            client, "/api/results/{}/release".format(visit["visitId"]),
            {"claimedBy": "Ana Reyes", "verification": "Claim code", "claimCode": code},
        )
        self.assertEqual(released.status_code, 200, released.get_json())
        slip = client.get(released.get_json()["slipUrl"])
        self.assertEqual(slip.status_code, 200)
        self.assertIn(b"Ana Reyes", slip.data)


class ReportTests(RqmsTestCase):
    def test_daily_report_uses_first_call_time_for_waiting(self):
        a = self.register("Ana")
        self.register("Ben")
        self.advance(10)
        queue.call_next(1, self.staff)          # Ana waited 10 min
        queue.apply_action(a["visitId"], "requeue", self.staff)
        self.advance(5)
        b = queue.call_next(1, self.staff)      # Ben waited 15 min
        self.advance(20)
        queue.apply_action(b["visitId"], "complete", self.staff)
        report = reports.daily(date(2026, 11, 24))
        summary = report["summary"]
        self.assertEqual(summary["registered"], 2)
        self.assertEqual(summary["completed"], 1)
        self.assertEqual(summary["wait"]["average"], 12.5)
        self.assertEqual(summary["examTime"]["average"], 20.0)
        self.assertEqual(report["byRoom"][0]["label"], "X-Ray Room 1")

    def test_monthly_report_totals_and_filters(self):
        self.register("Ana Reyes")
        self.register("Ben Cruz", room_id=3, service_id=2)
        data = reports.monthly(2026, 11, search="ana")
        self.assertEqual(data["total"], 2)
        self.assertEqual(data["shown"], 1)
        self.assertEqual(data["monthlyTotals"][0]["label"], "November 2026")

    def test_report_endpoints(self):
        self.register("Ana Reyes")
        staff = self.client("staff")
        self.assertEqual(staff.get("/api/reports/daily?date=2026-11-24").status_code, 200)
        self.assertEqual(staff.get("/api/admin/reports/monthly").status_code, 403)
        admin = self.client("admin")
        response = admin.get("/api/admin/reports/monthly?year=2026&month=11&status=All")
        self.assertEqual(response.status_code, 200, response.get_json())


class AdminTests(RqmsTestCase):
    def test_create_staff_forces_password_change(self):
        client = self.client("admin")
        created = self.post(client, "/api/admin/accounts", {"username": "tech1", "fullName": "Rad Tech", "password": "TempPass12"})
        self.assertEqual(created.status_code, 201, created.get_json())
        row = db.query_one("SELECT role, must_change_password FROM users WHERE username = 'tech1'")
        self.assertEqual((row["role"], row["must_change_password"]), ("Staff", 1))
        duplicate = self.post(client, "/api/admin/accounts", {"username": "TECH1", "fullName": "Rad Tech", "password": "TempPass12"})
        self.assertEqual(duplicate.status_code, 400)

    def test_activity_log_shows_the_authors_own_shift(self):
        accounts.save_assignment(date(2026, 11, 24), "Morning", 3, 1, self.admin)  # nurse: morning
        accounts.save_assignment(date(2026, 11, 24), "Night", 2, None, self.admin)   # staff: night
        self.register("Ana")  # logged by staff (user 2)
        logs = accounts.activity_logs(activity_type="Patient Registered")
        self.assertEqual(logs[0]["shift"], "Night")
        self.assertEqual(accounts.activity_logs(shift="Morning", activity_type="Patient Registered"), [])

    def test_deleting_staff_keeps_their_history(self):
        self.register("Ana")
        accounts.delete_staff(2, self.admin)
        row = db.query_one("SELECT user_id, actor_username FROM activity_logs WHERE activity_type = 'Patient Registered'")
        self.assertIsNone(row["user_id"])
        self.assertEqual(row["actor_username"], "staff")
        visit = db.query_one("SELECT registered_by FROM visits")
        self.assertIsNone(visit["registered_by"])

    def test_room_with_patients_cannot_be_deactivated(self):
        self.register("Ana")
        with self.assertRaises(QueueError):
            accounts.save_room(1, "X-Ray Room 1", 1, 1, False, self.admin)
        accounts.save_room(2, "X-Ray Room 2", 1, 2, False, self.admin)
        names = [room["roomName"] for room in accounts.catalog()["rooms"]]
        self.assertNotIn("X-Ray Room 2", names)

    def test_sms_admin_endpoints(self):
        client = self.client("admin")
        queued = self.post(client, "/api/admin/sms/test", {"mobileNo": "0917 123 4567"})
        self.assertEqual(queued.status_code, 200, queued.get_json())
        listing = client.get("/api/admin/sms").get_json()
        self.assertEqual(listing["messages"][0]["recipient"], "0917 *** 4567")
        self.assertEqual(listing["messages"][0]["status"], "Queued")


if __name__ == "__main__":
    unittest.main()
