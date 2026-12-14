import unittest
from datetime import timedelta
from unittest.mock import patch

from config import Config
from rqms import clock, db, outbox, sms
from rqms.sms import SimulatedModem, Sim800cModem, SmsError
from rqms.sms_worker import SmsWorker
from rqms.validation import ValidationError, ph_mobile
from tests.base import RqmsTestCase


class TextTests(unittest.TestCase):
    def test_accents_become_plain_letters_and_lines_join(self):
        self.assertEqual(sms.to_sms_text("Peñafiel\nRoom é"), "Penafiel Room e")

    def test_every_message_fits_one_sms_even_with_long_room_names(self):
        room = "Interventional Radiology Suite Number Two West Wing"[:50]
        for message in (
            sms.reminder_message("R-123", 5, room),
            sms.called_message("R-123", room),
            sms.emergency_message("R-123", room),
            sms.result_ready_message("R-123"),
        ):
            self.assertLessEqual(len(message), 160, message)
            self.assertIn("R-123", message)

    def test_philippine_mobile_formats(self):
        for raw in ("09171234567", "0917 123 4567", "+639171234567", "639171234567", "9171234567"):
            self.assertEqual(ph_mobile(raw), "+639171234567")
        for bad in ("12345", "08171234567", "+19171234567", "0917123456"):
            with self.assertRaises(ValidationError):
                ph_mobile(bad)


class FakeSerial:
    """Pretends to be a SIM800C: answers AT commands from a script."""

    def __init__(self, fail_send=False):
        self.written = []
        self.pending = b""
        self.fail_send = fail_send
        self.closed = False

    @property
    def in_waiting(self):
        return len(self.pending)

    def reset_input_buffer(self):
        self.pending = b""

    def write(self, data):
        self.written.append(data)
        text = data.decode()
        if text.startswith("AT+CPIN?"):
            self.pending += b"\r\n+CPIN: READY\r\n\r\nOK\r\n"
        elif text.startswith("AT+CREG?"):
            self.pending += b"\r\n+CREG: 0,1\r\n\r\nOK\r\n"
        elif text.startswith("AT+CSQ"):
            self.pending += b"\r\n+CSQ: 18,0\r\n\r\nOK\r\n"
        elif text.startswith("AT+CMGS"):
            self.pending += b"\r\n> "
        elif text.endswith("\x1a"):
            self.pending += b"\r\n+CMS ERROR: 38\r\n" if self.fail_send else b"\r\n+CMGS: 42\r\n\r\nOK\r\n"
        elif text.startswith("AT"):
            self.pending += b"\r\nOK\r\n"

    def read(self, size):
        chunk, self.pending = self.pending[:size], self.pending[size:]
        return chunk

    def close(self):
        self.closed = True


class ModemTests(unittest.TestCase):
    def test_sim800c_sends_with_echo_off_and_reuses_the_port(self):
        serial = FakeSerial()
        opened = []

        def factory(*args, **kwargs):
            opened.append(args)
            return serial

        modem = Sim800cModem(port="COM9", serial_factory=factory)
        modem.send("+639171234567", "Hello")
        modem.send("+639171234567", "Again")
        commands = [w.decode() for w in serial.written]
        self.assertEqual(len(opened), 1)
        self.assertIn("ATE0\r", commands)
        self.assertIn('AT+CMGS="+639171234567"\r', commands)
        self.assertIn("Hello\x1a", commands)
        self.assertEqual(modem.last_signal, 18)

    def test_network_error_raises_and_closes_port(self):
        serial = FakeSerial(fail_send=True)
        modem = Sim800cModem(port="COM9", serial_factory=lambda *a, **k: serial)
        with self.assertRaises(SmsError):
            modem.send("+639171234567", "Hello")
        self.assertTrue(serial.closed)

    def test_busy_port_gives_clear_message(self):
        def factory(*args, **kwargs):
            raise OSError("PermissionError(13, 'Access is denied.')")

        modem = Sim800cModem(port="COM3", serial_factory=factory)
        with self.assertRaises(SmsError) as ctx:
            modem.send("+639171234567", "Hello")
        self.assertIn("COM3", str(ctx.exception))


class FlakyModem(SimulatedModem):
    def __init__(self, failures):
        super().__init__()
        self.failures = failures

    def send(self, number, text):
        if self.failures > 0:
            self.failures -= 1
            raise SmsError("network busy")
        super().send(number, text)


class OutboxTests(RqmsTestCase):
    def queue_message(self, message_type="Test Message", dedupe=None):
        with db.transaction() as cur:
            return outbox.enqueue(cur, message_type, "+639171234567", "hello", dedupe_key=dedupe)

    def test_dedupe_key_blocks_a_second_copy(self):
        self.assertTrue(self.queue_message(dedupe="reminder:1"))
        self.assertFalse(self.queue_message(dedupe="reminder:1"))
        self.assertEqual(len(self.outbox()), 1)

    def test_sends_highest_priority_first(self):
        self.queue_message("Result Ready")
        self.queue_message("Patient Called")
        modem = SimulatedModem()
        outbox.send_one(modem)
        self.assertEqual(self.outbox("Patient Called")[0]["status"], "Simulated")
        self.assertEqual(self.outbox("Result Ready")[0]["status"], "Queued")

    def test_failures_retry_with_backoff_then_give_up(self):
        self.queue_message()
        modem = FlakyModem(failures=10)
        outbox.send_one(modem)
        row = self.outbox()[0]
        self.assertEqual((row["status"], row["attempts"]), ("Queued", 1))
        self.assertIsNone(outbox.send_one(modem))  # not due yet
        for _ in range(Config.SMS_MAX_ATTEMPTS):
            self.advance(10)
            outbox.send_one(modem)
        row = self.outbox()[0]
        self.assertEqual((row["status"], row["attempts"]), ("Failed", Config.SMS_MAX_ATTEMPTS))
        self.assertTrue(outbox.retry(row["sms_id"]))
        outbox.send_one(SimulatedModem())
        self.assertEqual(self.outbox()[0]["status"], "Simulated")

    def test_stuck_sending_messages_are_recovered(self):
        self.queue_message()
        outbox.claim_next()
        self.assertEqual(self.outbox()[0]["status"], "Sending")
        self.advance(6)
        self.assertEqual(outbox.recover_stuck(), 1)
        self.assertEqual(self.outbox()[0]["status"], "Queued")

    def test_old_recipients_are_masked(self):
        self.queue_message()
        self.advance(91 * 24 * 60)
        self.assertEqual(outbox.mask_old_recipients(), 1)
        self.assertEqual(self.outbox()[0]["recipient"], "***4567")

    def test_worker_cycle_sends_queued_messages(self):
        self.register("Ana", mobile="+639171234567", sms=True)
        from rqms import queue

        queue.call_next(1, self.staff)
        modem = SimulatedModem()
        worker = SmsWorker(modem)
        self.assertEqual(worker.run_once(), 1)
        self.assertEqual(modem.sent[0][0], "+639171234567")


if __name__ == "__main__":
    unittest.main()
