import unittest
from datetime import timedelta
from unittest.mock import patch

from config import Config
from rqms import clock, db, queue
from rqms.queue import QueueError
from tests.base import RqmsTestCase


class RegistrationTests(RqmsTestCase):
    def test_numbers_are_sequential_and_restart_each_day(self):
        first = self.register("Ana Reyes")
        ultrasound = self.register("Ben Cruz", room_id=3, service_id=2)
        second_xray = self.register("Carla Lim")
        self.assertEqual(first["queueCode"], "R-1124-001")
        self.assertEqual(ultrasound["queueCode"], "U-1124-001")
        self.assertEqual(second_xray["queueCode"], "R-1124-002")
        clock.freeze(clock.now() + timedelta(days=1))
        next_day = self.register("Dina Cruz")
        self.assertEqual(next_day["queueCode"], "R-1125-001")
        self.assertEqual(first["queueCode"], "R-1124-001")
        self.assertEqual(queue.get_visit(first["visitId"])["visitDate"], "2026-11-24")
        self.assertTrue(queue.get_visit(first["visitId"])["isPreviousDay"])
        self.assertFalse(next_day["isPreviousDay"])

    def test_each_service_has_an_independent_daily_sequence(self):
        xray = [self.register("X-Ray {}".format(i))["queueCode"] for i in range(1, 4)]
        ultrasound = [
            self.register("Ultrasound {}".format(i), room_id=3, service_id=2)["queueCode"]
            for i in range(1, 4)
        ]
        ct_scan = [
            self.register("CT {}".format(i), room_id=4, service_id=3)["queueCode"]
            for i in range(1, 4)
        ]
        self.assertEqual(xray, ["R-1124-001", "R-1124-002", "R-1124-003"])
        self.assertEqual(ultrasound, ["U-1124-001", "U-1124-002", "U-1124-003"])
        self.assertEqual(ct_scan, ["C-1124-001", "C-1124-002", "C-1124-003"])

    def test_concurrent_registrations_do_not_duplicate_service_numbers(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier

        barrier = Barrier(4)

        def register(index):
            barrier.wait()
            return self.register("Concurrent {}".format(index))["queueCode"]

        with ThreadPoolExecutor(max_workers=4) as executor:
            codes = list(executor.map(register, range(4)))
        self.assertEqual(sorted(codes), ["R-1124-001", "R-1124-002", "R-1124-003", "R-1124-004"])

    def test_claim_codes_are_unique_and_not_sequential(self):
        codes = {db.query_one("SELECT claim_code FROM visits WHERE visit_id = %s", (self.register("Pat " + c)["visitId"],))["claim_code"]
                 for c in "ABCDEFGHIJ"}
        self.assertEqual(len(codes), 10)
        self.assertTrue(all(len(code) == 8 for code in codes))

    def test_same_hospital_number_reuses_the_patient_record(self):
        fields = {
            "patientName": "Ana Reyes", "hospitalNo": "HN-1", "birthDate": None, "mobileNo": None,
            "smsOptIn": False, "serviceId": 1, "roomId": 1, "priority": "Regular", "priorityReason": None,
        }
        a = queue.register(dict(fields), self.staff)
        b = queue.register(dict(fields, patientName="Ana M. Reyes"), self.staff)
        self.assertEqual(a["patientId"], b["patientId"])
        self.assertEqual(db.query_one("SELECT COUNT(*) AS n FROM patients")["n"], 1)

    def test_inactive_room_is_rejected(self):
        with db.transaction() as cur:
            cur.execute("UPDATE rooms SET is_active = 0 WHERE room_id = 2")
        with self.assertRaises(Exception):
            self.register("Ana Reyes", room_id=2)


class OrderingTests(RqmsTestCase):
    def codes_in_room(self, room_id=1):
        board = queue.dashboard(room_id)
        return [v["queueCode"] for v in board["visits"] if v["status"] == "Waiting"]

    def test_emergency_then_priority_then_regular_first_come_first_served(self):
        self.register("Regular One")                       # R-1124-001
        self.advance(1)
        self.register("Priority One", priority="Priority")  # R-1124-002
        self.advance(1)
        self.register("Regular Two")                       # R-1124-003
        self.advance(1)
        self.register("Emergency One", priority="Emergency")  # R-1124-004
        self.assertEqual(
            self.codes_in_room(),
            ["R-1124-004", "R-1124-002", "R-1124-001", "R-1124-003"],
        )

    def test_aging_lifts_a_long_waiting_regular_patient(self):
        self.register("Regular Early")  # R-1124-001 at 09:00
        self.advance(30)
        self.register("Priority Later", priority="Priority")  # R-1124-002 at 09:30
        self.assertEqual(self.codes_in_room(), ["R-1124-002", "R-1124-001"])
        self.advance(15)  # R-1124-001 has now waited 45 minutes
        self.assertEqual(self.codes_in_room(), ["R-1124-001", "R-1124-002"])
        aged = [v for v in queue.dashboard(1)["visits"] if v["queueCode"] == "R-1124-001"][0]
        self.assertTrue(aged["agingApplied"])

    def test_aging_can_be_turned_off(self):
        with patch.object(Config, "AGING_MINUTES", 0):
            self.register("Regular Early")
            self.advance(300)
            self.register("Priority Later", priority="Priority")
            self.assertEqual(self.codes_in_room(), ["R-1124-002", "R-1124-001"])

    def test_rooms_have_separate_queues(self):
        self.register("Room One A", room_id=1)
        self.register("Room Three A", room_id=3, service_id=2)
        self.register("Room One B", room_id=1)
        self.assertEqual(self.codes_in_room(1), ["R-1124-001", "R-1124-002"])
        self.assertEqual(self.codes_in_room(3), ["U-1124-001"])


class CallingTests(RqmsTestCase):
    def test_call_next_takes_first_in_that_room_only(self):
        self.register("Other Room", room_id=3, service_id=2)
        self.register("This Room", room_id=1)
        called = queue.call_next(1, self.staff)
        self.assertEqual(called["queueCode"], "R-1124-001")
        self.assertEqual(called["status"], "Called")
        self.assertEqual(called["callCount"], 1)

    def test_call_next_refuses_while_room_is_busy_no_more_loop(self):
        self.register("Ana")
        self.register("Ben")
        queue.call_next(1, self.staff)
        with self.assertRaises(QueueError) as ctx:
            queue.call_next(1, self.staff)
        self.assertIn("still with R-1124-001", str(ctx.exception))

    def test_full_cycle_calls_everyone_in_order(self):
        for name in ("Ana", "Ben", "Cris", "Dina"):
            self.register(name)
            self.advance(1)
        called = []
        for _ in range(4):
            visit = queue.call_next(1, self.staff)
            called.append(visit["patientName"])
            queue.apply_action(visit["visitId"], "complete", self.staff)
        self.assertEqual(called, ["Ana", "Ben", "Cris", "Dina"])

    def test_requeue_goes_to_the_back_of_its_level(self):
        for name in ("Ana", "Ben", "Cris"):
            self.register(name)
            self.advance(1)
        ana = queue.call_next(1, self.staff)
        queue.apply_action(ana["visitId"], "requeue", self.staff)
        order = [v["patientName"] for v in queue.dashboard(1)["visits"] if v["status"] == "Waiting"]
        self.assertEqual(order, ["Ben", "Cris", "Ana"])
        # registration time is untouched for reports
        row = db.query_one("SELECT registered_at, queue_time, first_called_at FROM visits WHERE visit_id = %s", (ana["visitId"],))
        self.assertLess(row["registered_at"], row["queue_time"])
        self.assertIsNotNone(row["first_called_at"])

    def test_hold_keeps_place_and_resume_returns_it(self):
        ana = self.register("Ana")
        self.advance(1)
        self.register("Ben")
        queue.apply_action(ana["visitId"], "hold", self.staff, note="Went to the restroom")
        self.assertEqual(queue.call_next(1, self.staff)["patientName"], "Ben")

    def test_re_announce_increments_call_count(self):
        visit = self.register("Ana")
        queue.call_next(1, self.staff)
        again = queue.apply_action(visit["visitId"], "recall", self.staff)
        self.assertEqual(again["callCount"], 2)
        self.assertEqual(again["status"], "Called")


class StatusRuleTests(RqmsTestCase):
    def test_complete_requires_called_or_serving(self):
        visit = self.register("Ana")
        with self.assertRaises(QueueError):
            queue.apply_action(visit["visitId"], "complete", self.staff)

    def test_completed_visit_cannot_be_skipped_recalled_or_completed_again(self):
        visit = self.register("Ana")
        queue.call_next(1, self.staff)
        queue.apply_action(visit["visitId"], "complete", self.staff)
        for action in ("skip", "requeue", "complete", "cancel", "call", "hold"):
            with self.assertRaises(QueueError, msg=action):
                queue.apply_action(visit["visitId"], action, self.staff)

    def test_completion_creates_a_processing_result_once(self):
        visit = self.register("Ana")
        queue.call_next(1, self.staff)
        queue.apply_action(visit["visitId"], "start", self.staff)
        queue.apply_action(visit["visitId"], "complete", self.staff)
        rows = db.query("SELECT status FROM exam_results WHERE visit_id = %s", (visit["visitId"],))
        self.assertEqual([row["status"] for row in rows], ["Processing"])

    def test_change_room_only_while_waiting(self):
        visit = self.register("Ana")
        moved = queue.change_room(visit["visitId"], 2, self.staff)
        self.assertEqual(moved["roomName"], "X-Ray Room 2")
        queue.call_next(2, self.staff)
        with self.assertRaises(QueueError):
            queue.change_room(visit["visitId"], 1, self.staff)

    def test_every_change_is_audited(self):
        visit = self.register("Ana")
        queue.call_next(1, self.staff)
        queue.apply_action(visit["visitId"], "complete", self.staff)
        types = [row["activity_type"] for row in db.query("SELECT activity_type FROM activity_logs ORDER BY log_id")]
        self.assertEqual(types, ["Patient Registered", "Patient Called", "Exam Completed"])

    def test_stale_visits_close_but_serving_ones_stay(self):
        waiting = self.register("Ana")
        serving = self.register("Ben", room_id=2)
        queue.call_next(2, self.staff)
        queue.apply_action(serving["visitId"], "start", self.staff)
        self.advance(13 * 60)
        self.assertEqual(queue.close_stale_visits(), 1)
        self.assertEqual(queue.get_visit(waiting["visitId"])["status"], "Cancelled")
        self.assertEqual(queue.get_visit(serving["visitId"])["status"], "Serving")


class ReminderTests(RqmsTestCase):
    def test_reminder_sent_once_when_five_are_ahead(self):
        for i in range(6):
            self.register("Patient {}".format(i))
            self.advance(1)
        target = self.register("Text Me", mobile="+639171234567", sms=True)  # 6 ahead
        self.assertEqual(self.outbox("Queue Reminder"), [])
        first = queue.call_next(1, self.staff)  # 5 ahead now
        reminders = self.outbox("Queue Reminder")
        self.assertEqual(len(reminders), 1)
        self.assertIn("5 patients are ahead", reminders[0]["message"])
        queue.apply_action(first["visitId"], "complete", self.staff)
        queue.call_next(1, self.staff)
        queue.schedule_reminders()
        self.assertEqual(len(self.outbox("Queue Reminder")), 1)
        self.assertEqual(reminders[0]["visit_id"], target["visitId"])

    def test_no_reminder_when_registered_close_to_the_front_or_not_opted_in(self):
        self.register("Ahead")
        self.register("Close", mobile="+639171234567", sms=True)
        for i in range(7):
            self.register("Filler {}".format(i))
        self.register("No Consent", mobile="+639171234568", sms=False)
        queue.schedule_reminders()
        self.assertEqual(self.outbox("Queue Reminder"), [])

    def test_call_sends_please_proceed_sms_to_opted_in_patient(self):
        self.register("Ana", mobile="+639171234567", sms=True)
        queue.call_next(1, self.staff)
        called = self.outbox("Patient Called")
        self.assertEqual(len(called), 1)
        self.assertIn("R-1124-001, it is your turn. Please proceed to X-Ray Room 1", called[0]["message"])


class EmergencyTests(RqmsTestCase):
    def test_emergency_patient_notifies_only_that_rooms_waiting_patients_once(self):
        self.register("Same Room", room_id=1, mobile="+639171230001", sms=True)
        self.register("Other Room", room_id=3, service_id=2, mobile="+639171230002", sms=True)
        self.register("No Consent", room_id=1)
        emergency = self.register("Trauma", room_id=1, priority="Emergency")
        notices = self.outbox("Emergency Notice")
        self.assertEqual([n["recipient"] for n in notices], ["+639171230001"])
        cases = queue.open_emergencies()
        self.assertEqual([(c["roomName"], c["triggerQueueCode"]) for c in cases], [("X-Ray Room 1", emergency["queueCode"])])
        self.register("Trauma Two", room_id=1, priority="Emergency")
        self.assertEqual(len(self.outbox("Emergency Notice")), 1)  # never twice for the same visit

    def test_completing_the_emergency_patient_ends_its_case(self):
        emergency = self.register("Trauma", priority="Emergency")
        queue.call_next(1, self.staff)
        queue.apply_action(emergency["visitId"], "complete", self.staff)
        self.assertEqual(queue.open_emergencies(), [])

    def test_department_emergency_is_single_and_can_be_ended(self):
        self.register("Waiting", room_id=4, service_id=3, mobile="+639171230003", sms=True)
        first_id, created = queue.activate_emergency(None, self.staff)
        second_id, created_again = queue.activate_emergency(None, self.staff)
        self.assertTrue(created)
        self.assertFalse(created_again)
        self.assertEqual(first_id, second_id)
        self.assertEqual(len(self.outbox("Emergency Notice")), 1)
        display = queue.display()
        self.assertTrue(display["emergency"]["department"])
        queue.end_emergency(first_id, self.staff)
        self.assertEqual(queue.open_emergencies(), [])


class DisplayTests(RqmsTestCase):
    def test_display_shows_codes_and_rooms_but_no_personal_data(self):
        self.register("Ana Reyes", mobile="+639171234567", sms=True)
        self.register("Ben Cruz")
        queue.call_next(1, self.staff)
        data = queue.display()
        room = data["rooms"][0]
        self.assertEqual(room["nowServing"]["queueCode"], "R-1124-001")
        self.assertEqual(room["next"], ["R-1124-002"])
        text = str(data)
        for secret in ("Ana", "Reyes", "+63917", "claim"):
            self.assertNotIn(secret, text)

    def test_display_groups_upcoming_patients_by_room_in_queue_order(self):
        self.register("Regular One")
        self.register("Priority One", priority="Priority")
        other_room = self.register("Ultrasound One", room_id=3, service_id=2)
        self.register("Emergency One", priority="Emergency")

        data = queue.display()
        queues = {item["roomId"]: item for item in data["waitingQueues"]}
        self.assertEqual(
            [(patient["queueCode"], patient["serviceName"], patient["position"])
             for patient in queues[1]["patients"]],
            [("R-1124-003", "X-Ray", 1), ("R-1124-002", "X-Ray", 2), ("R-1124-001", "X-Ray", 3)],
        )
        self.assertEqual(queues[3]["patients"][0], {
            "queueCode": other_room["queueCode"],
            "serviceName": "Ultrasound",
            "roomName": "Ultrasound Room",
            "position": 1,
        })

        queue.call_next(1, self.staff)
        updated = {item["roomId"]: item for item in queue.display()["waitingQueues"]}
        self.assertEqual(updated[1]["patients"][0]["queueCode"], "R-1124-002")

    def test_display_emergency_notices_are_service_specific_and_aggregate_active_cases(self):
        first_xray = self.register("X-Ray Emergency One", priority="Emergency")
        self.register("X-Ray Emergency Two", room_id=2, priority="Emergency")
        ultrasound = self.register("Ultrasound Emergency", room_id=3, service_id=2, priority="Emergency")

        data = queue.display()
        notices = {item["serviceName"]: item for item in data["emergency"]["services"]}
        self.assertEqual(set(notices), {"X-Ray", "Ultrasound"})
        self.assertEqual(notices["X-Ray"]["activeCases"], 2)
        self.assertEqual(notices["Ultrasound"]["activeCases"], 1)
        statuses = {item["serviceName"]: item["status"] for item in data["serviceStatuses"]}
        self.assertEqual(statuses["X-Ray"], "EMERGENCY IN PROGRESS")
        self.assertEqual(statuses["Ultrasound"], "EMERGENCY IN PROGRESS")
        self.assertEqual(statuses["CT Scan"], "AVAILABLE")

        self.register("CT Emergency", room_id=4, service_id=3, priority="Emergency")
        data = queue.display()
        notices = {item["serviceName"]: item for item in data["emergency"]["services"]}
        self.assertEqual(set(notices), {"X-Ray", "Ultrasound", "CT Scan"})
        self.assertEqual(notices["CT Scan"]["activeCases"], 1)
        response = self.app.test_client().get("/api/display")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["emergency"]["services"][0]["activeCases"], 2)

        queue.call_next(1, self.staff)
        queue.apply_action(first_xray["visitId"], "complete", self.staff)
        notices = {item["serviceName"]: item for item in queue.display()["emergency"]["services"]}
        self.assertEqual(notices["X-Ray"]["activeCases"], 1)
        self.assertEqual(notices["Ultrasound"]["activeCases"], 1)
        self.assertEqual(notices["CT Scan"]["activeCases"], 1)
        self.assertEqual(ultrasound["serviceName"], "Ultrasound")

    def test_announce_key_changes_on_re_announce(self):
        visit = self.register("Ana")
        queue.call_next(1, self.staff)
        first = queue.display()["rooms"][0]["nowServing"]["announceKey"]
        queue.apply_action(visit["visitId"], "recall", self.staff)
        second = queue.display()["rooms"][0]["nowServing"]["announceKey"]
        self.assertNotEqual(first, second)


if __name__ == "__main__":
    unittest.main()
