import re
import unittest

from rqms import db, queue
from tests.base import RqmsTestCase

PAGES = ("/dashboard", "/patients", "/results", "/analytics", "/change-password")


class PageTests(RqmsTestCase):
    def assert_csp_safe(self, html, url):
        """The Content-Security-Policy forbids inline scripts and style attributes."""
        self.assertNotRegex(html, r"<script(?![^>]*\bsrc=)[^>]*>", url)
        self.assertNotRegex(html, r"\sstyle=", url)
        self.assertNotRegex(html, r"\son[a-z]+=", url)

    def test_staff_pages_render(self):
        client = self.client("staff")
        for url in PAGES:
            response = client.get(url)
            self.assertEqual(response.status_code, 200, url)
            html = response.get_data(as_text=True)
            self.assert_csp_safe(html, url)
            self.assertIn('name="csrf-token"', html)
            self.assertNotIn(">Admin<", html)
        self.assertEqual(client.get("/admin").status_code, 403)

    def test_admin_sees_admin_page_and_monthly_report(self):
        client = self.client("admin")
        admin = client.get("/admin")
        self.assertEqual(admin.status_code, 200)
        self.assert_csp_safe(admin.get_data(as_text=True), "/admin")
        self.assertIn("monthlySection", client.get("/analytics").get_data(as_text=True))

    def test_public_pages_are_csp_safe(self):
        client = self.app.test_client()
        for url in ("/", "/display"):
            self.assert_csp_safe(client.get(url).get_data(as_text=True), url)

    def test_registration_form_does_not_ask_for_hospital_number(self):
        response = self.client("staff").get("/dashboard")
        html = response.get_data(as_text=True)
        self.assertNotIn('name="hospitalNo"', html)

    def test_ticket_prints_code_claim_code_and_short_name(self):
        visit = self.register("Juan Dela Cruz", mobile="+639171234567", sms=True)
        code = db.query_one("SELECT claim_code FROM visits WHERE visit_id = %s", (visit["visitId"],))["claim_code"]
        html = self.client("staff").get("/print/ticket/{}".format(visit["visitId"])).get_data(as_text=True)
        self.assertIn("R-1124-001", html)
        self.assertIn(code[:4] + "-" + code[4:], html)
        self.assertIn("Juan C.", html)
        self.assertNotIn("Dela Cruz", html)
        self.assert_csp_safe(html, "ticket")

    def test_old_addresses_redirect(self):
        client = self.client("staff")
        self.assertEqual(client.get("/results-release").headers["Location"], "/results")
        self.assertEqual(client.get("/staff-analytics").headers["Location"], "/analytics")

    def test_unknown_visit_ticket_is_a_404_page(self):
        response = self.client("staff").get("/print/ticket/999")
        self.assertEqual(response.status_code, 404)

    def test_registration_api_validates_input(self):
        client = self.client("staff")
        bad = self.post(client, "/api/visits", {"patientName": "A", "serviceId": 1, "roomId": 1})
        self.assertEqual(bad.status_code, 400)
        self.assertEqual(bad.get_json()["field"], "patientName")
        no_mobile = self.post(client, "/api/visits", {"patientName": "Ana Reyes", "serviceId": 1, "roomId": 1, "smsOptIn": True})
        self.assertEqual(no_mobile.get_json()["field"], "mobileNo")
        no_reason = self.post(client, "/api/visits", {"patientName": "Ana Reyes", "serviceId": 1, "roomId": 1, "priority": "Priority"})
        self.assertEqual(no_reason.get_json()["field"], "priorityReason")
        good = self.post(client, "/api/visits", {
            "patientName": "Ana Reyes", "serviceId": 1, "roomId": 1, "priority": "Priority",
            "priorityReason": "Senior citizen", "mobileNo": "0917 123 4567", "smsOptIn": True,
        })
        self.assertEqual(good.status_code, 201, good.get_json())
        self.assertEqual(good.get_json()["visit"]["mobileMasked"], "0917 *** 4567")


if __name__ == "__main__":
    unittest.main()
