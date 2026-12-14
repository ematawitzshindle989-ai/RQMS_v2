"""SMS: message text builders and the SIM800C GSM modem driver.

Web requests never talk to the modem. They add rows to the sms_outbox table
(see outbox.enqueue) and the single background worker (sms_worker.py) sends
them one at a time through ONE long-lived serial connection.
"""

import re
import threading
import time
import unicodedata

from config import Config

SMS_LIMIT = 160


class SmsError(Exception):
    """The modem could not send a message (the worker will retry)."""


# --- Message text -------------------------------------------------------------

def to_sms_text(text):
    """Plain single-line ASCII (GSM 7-bit safe), max 160 characters.

    Accented letters keep their base letter (Peñafiel -> Penafiel) instead of
    turning into '?'. Line breaks become spaces because a carriage return
    inside AT+CMGS text mode starts a new prompt on the SIM800C.
    """
    text = unicodedata.normalize("NFKD", text or "")
    text = text.encode("ascii", "ignore").decode("ascii")
    text = re.sub(r"[\r\n\t]+", " ", text)
    text = re.sub(r"[^\x20-\x7E]", "", text)
    text = re.sub(r" {2,}", " ", text).strip()
    return text[:SMS_LIMIT]


def _fit(template, room_name, **values):
    """Fill a template, shortening the room name if the SMS would exceed 160 characters."""
    room = room_name or ""
    while True:
        message = to_sms_text(template.format(room=room, **values))
        if len(template.format(room=room, **values)) <= SMS_LIMIT or len(room) <= 8:
            return message
        room = room[: len(room) - 4].rstrip() + "."


def _sender():
    return Config.HOSPITAL_NAME + " Radiology"


def reminder_message(queue_code, ahead, room_name):
    people = "1 patient is" if ahead == 1 else "{} patients are".format(ahead)
    if ahead == 0:
        people = "you are next and no one is"
    return _fit(
        "{sender}: Queue {code} - {people} ahead of you for {room}. Please stay near the waiting area.",
        room_name, sender=_sender(), code=queue_code, people=people,
    )


def called_message(queue_code, room_name):
    return _fit(
        "{sender}: Queue {code}, it is your turn. Please proceed to {room} now.",
        room_name, sender=_sender(), code=queue_code,
    )


def emergency_message(queue_code, room_name=None):
    if room_name:
        return _fit(
            "{sender}: An emergency case is being attended to in {room}. Queue {code} may be delayed. Thank you for your patience.",
            room_name, sender=_sender(), code=queue_code,
        )
    return to_sms_text(
        "{}: An emergency case is being attended to. Queue {} may be delayed. Thank you for your patience.".format(
            _sender(), queue_code
        )
    )


def result_ready_message(queue_code):
    return to_sms_text(
        "{}: The result for queue {} is ready. Bring your claim code and a valid ID to the Radiology release counter.".format(
            _sender(), queue_code
        )
    )


def test_message():
    return to_sms_text("{}: RQMS test message. SMS sending works.".format(_sender()))


# --- Transports ---------------------------------------------------------------

class SimulatedModem:
    """SMS_MODE=simulation: records messages without sending anything."""

    mode = "simulation"
    delivered_status = "Simulated"

    def __init__(self):
        self.sent = []
        self.last_error = None

    def send(self, number, text):
        self.sent.append((number, text))

    def status(self):
        return {"mode": self.mode, "port": None, "connected": True, "lastError": None}

    def close(self):
        pass


class Sim800cModem:
    """SIM800C over USB serial, AT commands in text mode.

    The port stays open between messages (opening COM3 repeatedly caused
    'Access is denied' when two requests overlapped). A lock makes sure only one
    message is on the wire at a time.
    """

    mode = "sim800c"
    delivered_status = "Sent"
    READINESS_CHECK_SECONDS = 300

    def __init__(self, port=None, baudrate=None, timeout=None, serial_factory=None):
        self.port = port or Config.SIM800C_PORT
        self.baudrate = baudrate or Config.SIM800C_BAUDRATE
        self.timeout = timeout or Config.SIM800C_TIMEOUT
        self._serial_factory = serial_factory
        self._serial = None
        self._lock = threading.Lock()
        self._ready_checked = 0.0
        self.last_error = None
        self.last_signal = None

    # Low-level helpers
    def _open(self):
        if self._serial is not None:
            return
        factory = self._serial_factory
        if factory is None:
            import serial  # pyserial

            factory = serial.Serial
        try:
            self._serial = factory(
                self.port, self.baudrate, timeout=0.2, write_timeout=self.timeout,
                xonxoff=False, rtscts=False, dsrdtr=False,
            )
        except Exception as exc:
            self._serial = None
            raise SmsError(
                "Cannot open {}. Check that the SIM800C is plugged in and that no other program "
                "(Arduino Serial Monitor, PuTTY) is using the port. Details: {}".format(self.port, exc)
            ) from exc
        self._ready_checked = 0.0
        self._command("AT")
        self._command("ATE0")       # no echo: replies contain only modem output
        self._command("AT+CMGF=1")  # text mode
        self._command('AT+CSCS="GSM"')

    def _read_until(self, done, timeout, stage):
        deadline = time.monotonic() + timeout
        buffer = ""
        while time.monotonic() < deadline:
            chunk = self._serial.read(self._serial.in_waiting or 1)
            if chunk:
                buffer += chunk.decode("ascii", errors="replace")
                if re.search(r"(\+CMS ERROR|\+CME ERROR|\r\nERROR\r\n|^ERROR)", buffer):
                    raise SmsError("SIM800C error during {}: {}".format(stage, buffer.strip()))
                if done(buffer):
                    return buffer
        raise SmsError(
            "No reply from the SIM800C on {} during {} (waited {} s). Check the port and baud rate.".format(
                self.port, stage, int(timeout)
            )
        )

    def _command(self, command, timeout=None):
        self._serial.reset_input_buffer()
        self._serial.write(command.encode("ascii") + b"\r")
        return self._read_until(
            lambda text: "\r\nOK\r\n" in text or text.strip().endswith("OK"),
            timeout or self.timeout,
            command,
        )

    def _check_ready(self):
        if time.monotonic() - self._ready_checked < self.READINESS_CHECK_SECONDS:
            return
        if "+CPIN: READY" not in self._command("AT+CPIN?"):
            raise SmsError("SIM card not ready (AT+CPIN?). Check that the SIM is inserted and has no PIN lock.")
        registration = self._command("AT+CREG?")
        if not re.search(r"\+CREG:\s*\d+,\s*[15]\b", registration):
            raise SmsError("SIM800C is not registered on the mobile network. Check the antenna and signal.")
        signal = re.search(r"\+CSQ:\s*(\d+),", self._command("AT+CSQ"))
        self.last_signal = int(signal.group(1)) if signal else None
        self._ready_checked = time.monotonic()

    # Public API
    def send(self, number, text):
        if not re.fullmatch(r"\+639\d{9}", number or ""):
            raise SmsError("Invalid recipient number: {}".format(number))
        text = to_sms_text(text)
        with self._lock:
            try:
                self._open()
                self._check_ready()
                self._serial.reset_input_buffer()
                self._serial.write('AT+CMGS="{}"\r'.format(number).encode("ascii"))
                self._read_until(lambda t: ">" in t, self.timeout, "recipient prompt")
                self._serial.write(text.encode("ascii") + b"\x1a")
                self._read_until(
                    lambda t: re.search(r"\+CMGS:\s*\d+[\s\S]*OK", t) is not None,
                    60,
                    "send confirmation",
                )
                self.last_error = None
            except SmsError as exc:
                self.last_error = str(exc)
                self.close()
                raise
            except Exception as exc:  # serial errors, unplugged cable
                self.last_error = str(exc)
                self.close()
                raise SmsError("Lost connection to the SIM800C: {}".format(exc)) from exc

    def status(self):
        return {
            "mode": self.mode,
            "port": self.port,
            "connected": self._serial is not None,
            "signal": self.last_signal,
            "lastError": self.last_error,
        }

    def close(self):
        if self._serial is not None:
            try:
                self._serial.close()
            except Exception:
                pass
        self._serial = None


def create_modem(mode=None):
    mode = (mode or Config.SMS_MODE).lower()
    if mode == "sim800c":
        return Sim800cModem()
    if mode == "simulation":
        return SimulatedModem()
    raise ValueError("SMS_MODE must be 'sim800c' or 'simulation'.")
