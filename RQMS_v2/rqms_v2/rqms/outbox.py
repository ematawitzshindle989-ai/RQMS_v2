"""SMS outbox: queue messages in the database; the worker sends them later."""

from datetime import timedelta

from config import Config
from rqms import clock, db
from rqms.sms import SMS_LIMIT, SmsError, to_sms_text

SEND_PRIORITY = {
    "Patient Called": 1,
    "Emergency Notice": 2,
    "Queue Reminder": 3,
    "Result Ready": 4,
    "Test Message": 5,
}

# Wait before retry number 1, 2, 3 ...
RETRY_DELAYS = (timedelta(seconds=30), timedelta(minutes=2), timedelta(minutes=5))


def enqueue(cur, message_type, recipient, message, visit_id=None, dedupe_key=None, created_by=None):
    """Add one SMS inside the caller's transaction.

    Returns True if queued, False if an SMS with the same dedupe_key already
    exists (the UNIQUE key makes 'send once' a database rule, not a hope).
    """
    text = to_sms_text(message)
    if not text or len(text) > SMS_LIMIT:
        raise ValueError("SMS text must be 1-160 characters.")
    now = clock.now()
    cur.execute(
        """
        INSERT IGNORE INTO sms_outbox
          (visit_id, recipient, message_type, message, dedupe_key, send_priority,
           status, attempts, next_attempt_at, created_at, created_by)
        VALUES (%s, %s, %s, %s, %s, %s, 'Queued', 0, %s, %s, %s)
        """,
        (visit_id, recipient, message_type, text, dedupe_key, SEND_PRIORITY[message_type], now, now, created_by),
    )
    return cur.rowcount == 1


def claim_next():
    """Atomically take the next due message (status Queued -> Sending)."""
    now = clock.now()
    for _ in range(3):
        with db.transaction() as cur:
            row = cur.one(
                """
                SELECT sms_id, visit_id, recipient, message_type, message, attempts
                FROM sms_outbox
                WHERE status = 'Queued' AND next_attempt_at <= %s
                ORDER BY send_priority, next_attempt_at, sms_id
                LIMIT 1
                """,
                (now,),
            )
            if row is None:
                return None
            cur.execute(
                """
                UPDATE sms_outbox SET status = 'Sending', attempts = attempts + 1, next_attempt_at = %s
                WHERE sms_id = %s AND status = 'Queued'
                """,
                (now, row["sms_id"]),
            )
            if cur.rowcount == 1:
                row["attempts"] = int(row["attempts"]) + 1
                return row
    return None


def mark_sent(sms_id, status):
    with db.transaction() as cur:
        cur.execute(
            "UPDATE sms_outbox SET status = %s, sent_at = %s, last_error = NULL WHERE sms_id = %s",
            (status, clock.now(), sms_id),
        )


def mark_failed(sms_id, attempts, error):
    """Schedule a retry, or give up after SMS_MAX_ATTEMPTS."""
    error = str(error)[:255]
    with db.transaction() as cur:
        if attempts >= Config.SMS_MAX_ATTEMPTS:
            cur.execute(
                "UPDATE sms_outbox SET status = 'Failed', last_error = %s WHERE sms_id = %s",
                (error, sms_id),
            )
        else:
            delay = RETRY_DELAYS[min(attempts - 1, len(RETRY_DELAYS) - 1)]
            cur.execute(
                """
                UPDATE sms_outbox SET status = 'Queued', last_error = %s, next_attempt_at = %s
                WHERE sms_id = %s
                """,
                (error, clock.now() + delay, sms_id),
            )


def send_one(modem):
    """Send the next due message. Returns the sms_id handled, or None if nothing was due."""
    item = claim_next()
    if item is None:
        return None
    try:
        modem.send(item["recipient"], item["message"])
    except SmsError as exc:
        mark_failed(item["sms_id"], item["attempts"], exc)
    except Exception as exc:  # never let one bad message stop the worker
        mark_failed(item["sms_id"], item["attempts"], "Unexpected error: {}".format(exc))
    else:
        mark_sent(item["sms_id"], modem.delivered_status)
    return item["sms_id"]


def recover_stuck(older_than_minutes=5):
    """Messages left in 'Sending' by a crash or power cut go back to the queue."""
    cutoff = clock.now() - timedelta(minutes=older_than_minutes)
    with db.transaction() as cur:
        # next_attempt_at holds the claim time while a message is 'Sending'.
        cur.execute(
            "UPDATE sms_outbox SET status = 'Queued', next_attempt_at = %s WHERE status = 'Sending' AND next_attempt_at <= %s",
            (clock.now(), cutoff),
        )
        return cur.rowcount


def retry(sms_id):
    """Admin action: put a Failed or Cancelled message back in the queue."""
    with db.transaction() as cur:
        cur.execute(
            """
            UPDATE sms_outbox SET status = 'Queued', attempts = 0, next_attempt_at = %s, last_error = NULL
            WHERE sms_id = %s AND status IN ('Failed', 'Cancelled')
            """,
            (clock.now(), sms_id),
        )
        return cur.rowcount == 1


def mask_old_recipients(days=None):
    """Data minimisation: keep only the last 4 digits of old SMS recipients."""
    days = Config.SMS_LOG_RETENTION_DAYS if days is None else days
    if days <= 0:
        return 0
    cutoff = clock.now() - timedelta(days=days)
    with db.transaction() as cur:
        rows = cur.all(
            "SELECT sms_id, recipient FROM sms_outbox WHERE created_at < %s AND recipient NOT LIKE %s",
            (cutoff, "***%"),
        )
        for row in rows:
            cur.execute(
                "UPDATE sms_outbox SET recipient = %s WHERE sms_id = %s",
                ("***" + row["recipient"][-4:], row["sms_id"]),
            )
        return len(rows)


def recent(limit=100, status=None):
    sql = """
        SELECT o.sms_id, o.visit_id, v.queue_code, o.recipient, o.message_type, o.message,
               o.status, o.attempts, o.last_error, o.created_at, o.sent_at, o.next_attempt_at
        FROM sms_outbox o LEFT JOIN visits v ON v.visit_id = o.visit_id
    """
    params = []
    if status:
        sql += " WHERE o.status = %s"
        params.append(status)
    sql += " ORDER BY o.sms_id DESC LIMIT %s"
    params.append(int(limit))
    return db.query(sql, params)
