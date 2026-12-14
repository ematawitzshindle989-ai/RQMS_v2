"""Background worker: the only code that talks to the SIM800C.

Every couple of seconds it sends due SMS one at a time. It also runs the
periodic jobs: reminder scan (aging changes the order over time), closing
forgotten visits, recovering messages stuck in 'Sending', and masking old
phone numbers in the SMS log.
"""

import logging
import threading
import time

from rqms import outbox, queue, sms

log = logging.getLogger("rqms.sms_worker")


class SmsWorker(threading.Thread):
    POLL_SECONDS = 2
    REMINDER_EVERY = 30
    HOUSEKEEPING_EVERY = 15 * 60

    def __init__(self, modem=None):
        super().__init__(name="rqms-sms-worker", daemon=True)
        self.modem = modem or sms.create_modem()
        self._stop = threading.Event()
        self._last_reminders = 0.0
        self._last_housekeeping = 0.0
        self.started_at = None
        self.last_cycle_at = None
        self.last_error = None

    def stop(self):
        self._stop.set()

    def run_once(self):
        """One cycle; returns how many messages were handled. Used directly by tests."""
        now = time.monotonic()
        if now - self._last_housekeeping >= self.HOUSEKEEPING_EVERY:
            self._last_housekeeping = now
            outbox.recover_stuck()
            queue.close_stale_visits()
            outbox.mask_old_recipients()
        if now - self._last_reminders >= self.REMINDER_EVERY:
            self._last_reminders = now
            queue.schedule_reminders()
        handled = 0
        while handled < 20 and not self._stop.is_set():
            if outbox.send_one(self.modem) is None:
                break
            handled += 1
        self.last_cycle_at = time.time()
        return handled

    def run(self):
        self.started_at = time.time()
        try:
            outbox.recover_stuck(older_than_minutes=0)  # only this worker sends, so any 'Sending' row is stale
        except Exception as exc:
            log.warning("Could not recover stuck SMS: %s", exc)
        while not self._stop.is_set():
            try:
                self.run_once()
                self.last_error = None
            except Exception as exc:  # database down, etc.: keep running and try again
                self.last_error = str(exc)
                log.warning("SMS worker cycle failed: %s", exc)
                self._stop.wait(10)
            self._stop.wait(self.POLL_SECONDS)
        self.modem.close()

    def status(self):
        info = dict(self.modem.status())
        info.update(
            {
                "running": self.is_alive(),
                "lastCycleAt": self.last_cycle_at,
                "workerError": self.last_error,
            }
        )
        return info


_worker = None


def start(modem=None):
    global _worker
    if _worker is None or not _worker.is_alive():
        _worker = SmsWorker(modem)
        _worker.start()
    return _worker


def current():
    return _worker
