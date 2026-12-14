"""Queue engine: registration, ordering, per-room calling, status rules,
SMS reminders and emergency handling.

Ordering algorithm (per room)
-----------------------------
1. Emergency, then Priority (senior citizen, PWD, pregnant ...), then Regular.
2. Aging: a Regular patient who has waited AGING_MINUTES is ordered like a
   Priority patient, so Regular patients cannot wait forever.
3. Inside the same level: first come, first served (queue_time, then visit_id).

Every room has its own queue and at most one patient Called/Serving at a time.
"""

import secrets
from datetime import timedelta

from config import Config
from rqms import activity, clock, db, outbox, sms
from rqms.validation import ValidationError, mask_mobile

PRIORITY_RANK = {"Emergency": 0, "Priority": 1, "Regular": 2}
PRIORITIES = tuple(PRIORITY_RANK)
ACTIVE_STATUSES = ("Waiting", "On Hold", "Called", "Serving")
TERMINAL_STATUSES = ("Completed", "Skipped", "Cancelled")
ALL_STATUSES = ACTIVE_STATUSES + TERMINAL_STATUSES

# action: (statuses it may start from, resulting status, audit activity type, verb for messages)
ACTIONS = {
    "call": ({"Waiting"}, "Called", "Patient Called", "call"),
    "recall": ({"Called"}, "Called", "Patient Re-announced", "re-announce"),
    "start": ({"Called"}, "Serving", "Exam Started", "start the exam for"),
    "complete": ({"Called", "Serving"}, "Completed", "Exam Completed", "complete"),
    "skip": ({"Called"}, "Skipped", "Marked No-show", "mark as no-show"),
    "requeue": ({"Called", "Skipped"}, "Waiting", "Returned to Queue", "return to the queue"),
    "hold": ({"Waiting"}, "On Hold", "Placed on Hold", "place on hold"),
    "resume": ({"On Hold"}, "Waiting", "Resumed from Hold", "resume"),
    "cancel": ({"Waiting", "On Hold", "Called", "Skipped"}, "Cancelled", "Visit Cancelled", "cancel"),
}

CLAIM_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # no 0/O or 1/I/L look-alikes
SERVICE_PREFIXES = {
    "ultrasound": "U",
    "ct scan": "C",
    "mri": "M",
    "mammography": "MG",
    "fluoroscopy": "F",
}


class QueueError(Exception):
    """A request that conflicts with the queue's current state (HTTP 409 / 404)."""

    def __init__(self, message, status_code=409):
        super().__init__(message)
        self.status_code = status_code


# --- Helpers ------------------------------------------------------------------

def allowed_actions(status):
    actions = [name for name, (sources, _, _, _) in ACTIONS.items() if status in sources]
    if status in ("Waiting", "On Hold"):
        actions.append("changeRoom")
    return actions


def order_key(visit, now=None):
    """Sort key for a waiting visit. Returns (key, aged)."""
    now = now or clock.now()
    rank = PRIORITY_RANK.get(visit["priority"], 2)
    queue_time = clock.to_datetime(visit["queue_time"])
    aged = False
    if rank == 2 and Config.AGING_MINUTES > 0 and now - queue_time >= timedelta(minutes=Config.AGING_MINUTES):
        rank, aged = 1, True
    return (rank, queue_time, visit["visit_id"]), aged


def sort_waiting(visits, now=None):
    now = now or clock.now()
    keyed = []
    for visit in visits:
        key, aged = order_key(visit, now)
        keyed.append((key, aged, visit))
    keyed.sort(key=lambda item: item[0])
    return [(visit, aged) for _, aged, visit in keyed]


def format_claim_code(code):
    return "{}-{}".format(code[:4], code[4:]) if code and len(code) == 8 else (code or "")


def ticket_name(full_name):
    """'Juan Dela Cruz' -> 'Juan D.' for printed tickets (less personal data on paper)."""
    parts = (full_name or "").split()
    if len(parts) < 2:
        return full_name or ""
    return "{} {}.".format(parts[0], parts[-1][0].upper())


def _minutes_between(start, end):
    start, end = clock.to_datetime(start), clock.to_datetime(end)
    if not start or not end:
        return None
    return max(0, round((end - start).total_seconds() / 60))


def visit_json(row, now=None, position=None, aged=False):
    now = now or clock.now()
    status = row["status"]
    visit_date = clock.to_date(row["visit_date"])
    waited_until = row.get("first_called_at") or (now if status in ACTIVE_STATUSES else row.get("closed_at"))
    return {
        "visitId": row["visit_id"],
        "visitDate": clock.iso(visit_date),
        "isPreviousDay": visit_date is not None and visit_date < now.date(),
        "queueNo": row["queue_no"],
        "queueCode": row["queue_code"],
        "patientId": row["patient_id"],
        "patientName": row["patient_name"],
        "hospitalNo": row.get("hospital_no") or "",
        "mobileMasked": mask_mobile(row.get("mobile_no")),
        "smsOptIn": bool(row["sms_opt_in"]),
        "serviceId": row["service_id"],
        "serviceName": row["service_name"],
        "roomId": row["room_id"],
        "roomName": row["room_name"],
        "priority": row["priority"],
        "priorityReason": row.get("priority_reason") or "",
        "status": status,
        "statusNote": row.get("status_note") or "",
        "registeredAt": clock.iso(row["registered_at"]),
        "queueTime": clock.iso(row["queue_time"]),
        "firstCalledAt": clock.iso(row.get("first_called_at")),
        "lastCalledAt": clock.iso(row.get("last_called_at")),
        "callCount": int(row.get("call_count") or 0),
        "servingStartedAt": clock.iso(row.get("serving_started_at")),
        "completedAt": clock.iso(row.get("completed_at")),
        "closedAt": clock.iso(row.get("closed_at")),
        "waitedMinutes": _minutes_between(row["registered_at"], waited_until),
        "aheadAtRegistration": int(row.get("ahead_at_registration") or 0),
        "resultStatus": row.get("result_status"),
        "position": position,
        "agingApplied": aged,
        "allowedActions": allowed_actions(status),
    }


VISIT_COLUMNS = """
    visit_id, visit_date, queue_no, queue_code, patient_id, patient_name, hospital_no,
    birth_date, mobile_no, service_id, service_name, room_id, room_name, priority,
    priority_reason, status, status_note, sms_opt_in, claim_code, ahead_at_registration,
    queue_time, registered_at, registered_by, first_called_at, last_called_at, call_count,
    called_by, serving_started_at, completed_at, completed_by, closed_at, reminder_queued_at,
    result_status, result_ready_at, result_released_at, result_released_to,
    result_release_verification
"""


def _visit_row(cur, visit_id):
    return cur.one("SELECT " + VISIT_COLUMNS + " FROM v_visit_details WHERE visit_id = %s", (visit_id,))


def get_visit(visit_id):
    with db.transaction() as cur:
        row = _visit_row(cur, visit_id)
    if not row:
        raise QueueError("Visit not found.", 404)
    return visit_json(row)


def _rooms(cur, include_inactive=False):
    sql = "SELECT room_id, room_name, default_service_id, display_order, is_active FROM rooms"
    if not include_inactive:
        sql += " WHERE is_active = 1"
    return cur.all(sql + " ORDER BY display_order, room_name")


# --- Registration ---------------------------------------------------------------

def _upsert_patient(cur, fields, now):
    hospital_no = fields.get("hospitalNo")
    if hospital_no:
        row = cur.one("SELECT patient_id FROM patients WHERE hospital_no = %s FOR UPDATE", (hospital_no,))
        if row:
            cur.execute(
                """
                UPDATE patients
                SET full_name = %s,
                    birth_date = COALESCE(%s, birth_date),
                    mobile_no = COALESCE(%s, mobile_no),
                    updated_at = %s
                WHERE patient_id = %s
                """,
                (fields["patientName"], fields.get("birthDate"), fields.get("mobileNo"), now, row["patient_id"]),
            )
            return row["patient_id"]
    try:
        cur.execute(
            """
            INSERT INTO patients (hospital_no, full_name, birth_date, mobile_no, created_at, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (hospital_no, fields["patientName"], fields.get("birthDate"), fields.get("mobileNo"), now, now),
        )
    except Exception as exc:
        if hospital_no and db.is_duplicate_error(exc):  # registered at the same moment elsewhere
            row = cur.one("SELECT patient_id FROM patients WHERE hospital_no = %s", (hospital_no,))
            return row["patient_id"]
        raise
    return cur.lastrowid


def _next_queue_number(cur, day):
    """Per-day counter. The row lock (FOR UPDATE) makes concurrent registrations wait their turn."""
    cur.execute("INSERT IGNORE INTO queue_counters (counter_date, last_number) VALUES (%s, 0)", (day,))
    current = cur.scalar("SELECT last_number FROM queue_counters WHERE counter_date = %s FOR UPDATE", (day,))
    number = int(current or 0) + 1
    cur.execute("UPDATE queue_counters SET last_number = %s WHERE counter_date = %s", (number, day))
    return number


def _next_service_queue_number(cur, day, service_id):
    cur.execute(
        """
        INSERT IGNORE INTO service_queue_counters (counter_date, service_id, last_number)
        VALUES (%s, %s, 0)
        """,
        (day, service_id),
    )
    current = cur.scalar(
        "SELECT last_number FROM service_queue_counters "
        "WHERE counter_date = %s AND service_id = %s FOR UPDATE",
        (day, service_id),
    )
    number = int(current or 0) + 1
    cur.execute(
        "UPDATE service_queue_counters SET last_number = %s "
        "WHERE counter_date = %s AND service_id = %s",
        (number, day, service_id),
    )
    return number


def _service_queue_prefix(service):
    name = service["service_name"].strip().casefold()
    if name in ("x-ray", "xray"):
        return Config.QUEUE_PREFIX
    return SERVICE_PREFIXES.get(name, "S{}".format(service["service_id"]))


@db.retry_on_deadlock
def register(fields, actor):
    """Create a visit. `fields` is already validated by the route.

    Keys: patientName, hospitalNo, birthDate, mobileNo, smsOptIn, serviceId, roomId,
    priority, priorityReason.
    """
    now = clock.now()
    with db.transaction() as cur:
        service = cur.one(
            "SELECT service_id, service_name FROM services WHERE service_id = %s AND is_active = 1",
            (fields["serviceId"],),
        )
        if not service:
            raise ValidationError("Choose an available service.", "serviceId")
        room = cur.one(
            "SELECT room_id, room_name FROM rooms WHERE room_id = %s AND is_active = 1 FOR UPDATE",
            (fields["roomId"],),
        )
        if not room:
            raise ValidationError("Choose an available room.", "roomId")

        patient_id = _upsert_patient(cur, fields, now)
        day = now.date()
        number = _next_queue_number(cur, day)
        service_number = _next_service_queue_number(cur, day, service["service_id"])
        code = "{}-{}-{:03d}".format(
            _service_queue_prefix(service), day.strftime("%m%d"), service_number
        )

        waiting = cur.all(
            "SELECT visit_id, priority, queue_time FROM visits WHERE room_id = %s AND status = 'Waiting'",
            (room["room_id"],),
        )
        new_key = (PRIORITY_RANK[fields["priority"]], now, float("inf"))
        ahead = sum(1 for visit in waiting if order_key(visit, now)[0] < new_key)

        visit_id = None
        for _ in range(5):
            claim = "".join(secrets.choice(CLAIM_ALPHABET) for _ in range(8))
            try:
                cur.execute(
                    """
                    INSERT INTO visits
                      (visit_date, queue_no, queue_code, patient_id, service_id, room_id,
                       priority, priority_reason, status, sms_opt_in, sms_consent_at,
                       claim_code, ahead_at_registration, queue_time, registered_at, registered_by)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'Waiting', %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        now.date(), number, code, patient_id, service["service_id"], room["room_id"],
                        fields["priority"], fields.get("priorityReason"),
                        1 if fields["smsOptIn"] else 0, now if fields["smsOptIn"] else None,
                        claim, ahead, now, now, actor.get("userId"),
                    ),
                )
                visit_id = cur.lastrowid
                break
            except Exception as exc:
                if not db.is_duplicate_error(exc):
                    raise
                if "claim_code" not in str(exc).lower():
                    raise QueueError("A duplicate queue number was detected. Please try again.") from exc
        if visit_id is None:
            raise QueueError("Could not create a unique claim code. Please try again.")

        visit_ref = {"visitId": visit_id, "queueCode": code}
        activity.log(
            cur, actor, "Patient Registered",
            "{} registered for {} in {} ({}).".format(code, service["service_name"], room["room_name"], fields["priority"]),
            visit_ref,
        )
        if fields["priority"] == "Emergency":
            _activate_emergency(cur, room["room_id"], actor, trigger_visit_id=visit_id)

    schedule_reminders()
    return get_visit(visit_id)


def ticket(visit_id):
    """Data for the printed queue ticket."""
    with db.transaction() as cur:
        row = _visit_row(cur, visit_id)
    if not row:
        raise QueueError("Visit not found.", 404)
    return {
        "queueCode": row["queue_code"],
        "patientName": ticket_name(row["patient_name"]),
        "serviceName": row["service_name"],
        "roomName": row["room_name"],
        "priority": row["priority"],
        "registeredAt": clock.to_datetime(row["registered_at"]),
        "ahead": int(row["ahead_at_registration"] or 0),
        "claimCode": format_claim_code(row["claim_code"]),
        "smsOptIn": bool(row["sms_opt_in"]),
    }


# --- Calling and status changes ------------------------------------------------------

def _room_busy(cur, room_id, exclude_visit_id=None):
    row = cur.one(
        """
        SELECT visit_id, queue_code FROM visits
        WHERE room_id = %s AND status IN ('Called', 'Serving') AND visit_id <> %s
        LIMIT 1
        """,
        (room_id, exclude_visit_id or 0),
    )
    return row


def _mobile_for_visit(cur, visit_id):
    row = cur.one(
        "SELECT v.sms_opt_in, p.mobile_no FROM visits v JOIN patients p ON p.patient_id = v.patient_id WHERE v.visit_id = %s",
        (visit_id,),
    )
    if row and row["sms_opt_in"] and row["mobile_no"]:
        return row["mobile_no"]
    return None


def _do_call(cur, visit, room_name, actor, now):
    cur.execute(
        """
        UPDATE visits
        SET status = 'Called', first_called_at = COALESCE(first_called_at, %s),
            last_called_at = %s, call_count = call_count + 1, called_by = %s
        WHERE visit_id = %s AND status IN ('Waiting', 'Called')
        """,
        (now, now, actor.get("userId"), visit["visit_id"]),
    )
    if cur.rowcount != 1:
        raise QueueError("The queue changed while you were calling. Refresh and try again.")
    call_count = int(cur.scalar("SELECT call_count FROM visits WHERE visit_id = %s", (visit["visit_id"],)))
    mobile = _mobile_for_visit(cur, visit["visit_id"])
    if mobile:
        outbox.enqueue(
            cur, "Patient Called", mobile, sms.called_message(visit["queue_code"], room_name),
            visit_id=visit["visit_id"], dedupe_key="called:{}:{}".format(visit["visit_id"], call_count),
            created_by=actor.get("userId"),
        )
    return call_count


@db.retry_on_deadlock
def call_next(room_id, actor):
    """Call the first patient in this room's order. Refuses while the room is still busy."""
    now = clock.now()
    with db.transaction() as cur:
        room = cur.one("SELECT room_id, room_name FROM rooms WHERE room_id = %s FOR UPDATE", (room_id,))
        if not room:
            raise QueueError("Room not found.", 404)
        busy = _room_busy(cur, room_id)
        if busy:
            raise QueueError(
                "{} is still with {}. Complete the exam, mark a no-show, or return the patient to the queue first.".format(
                    room["room_name"], busy["queue_code"]
                )
            )
        waiting = cur.all(
            "SELECT visit_id, queue_code, priority, queue_time FROM visits WHERE room_id = %s AND status = 'Waiting'",
            (room_id,),
        )
        if not waiting:
            raise QueueError("No patients are waiting for {}.".format(room["room_name"]))
        visit, aged = sort_waiting(waiting, now)[0]
        _do_call(cur, visit, room["room_name"], actor, now)
        note = " (long wait, moved up by aging)" if aged else ""
        activity.log(
            cur, actor, "Patient Called", "{} called to {}{}.".format(visit["queue_code"], room["room_name"], note),
            {"visitId": visit["visit_id"], "queueCode": visit["queue_code"]},
        )
    schedule_reminders()
    return get_visit(visit["visit_id"])


def _lock_visit(cur, visit_id):
    """Lock the visit's room row, then the visit row. Every writer takes locks in this
    order (room -> visit), which keeps two staff from deadlocking each other."""
    found = cur.one("SELECT room_id FROM visits WHERE visit_id = %s", (visit_id,))
    if not found:
        raise QueueError("Visit not found.", 404)
    room = cur.one("SELECT room_id, room_name FROM rooms WHERE room_id = %s FOR UPDATE", (found["room_id"],))
    row = cur.one(
        "SELECT visit_id, queue_code, status, room_id FROM visits WHERE visit_id = %s FOR UPDATE",
        (visit_id,),
    )
    if row["room_id"] != room["room_id"]:
        raise QueueError("This visit was moved to another room just now. Refresh and try again.")
    row["room_name"] = room["room_name"]
    return row


@db.retry_on_deadlock
def apply_action(visit_id, action, actor, note=None):
    """Run one status change if the visit's current status allows it."""
    if action not in ACTIONS:
        raise QueueError("Unknown action.", 400)
    sources, target, activity_type, verb = ACTIONS[action]
    now = clock.now()
    user_id = actor.get("userId")
    with db.transaction() as cur:
        row = _lock_visit(cur, visit_id)
        if row["status"] not in sources:
            raise QueueError("{} is {}. You cannot {} it now.".format(row["queue_code"], row["status"], verb))
        visit_ref = {"visitId": row["visit_id"], "queueCode": row["queue_code"]}
        description = "{}: {} -> {}.".format(row["queue_code"], row["status"], target)

        if action in ("call", "recall"):
            if action == "call":
                busy = _room_busy(cur, row["room_id"], exclude_visit_id=visit_id)
                if busy:
                    raise QueueError("{} is still with {}.".format(row["room_name"], busy["queue_code"]))
            count = _do_call(cur, row, row["room_name"], actor, now)
            description = "{} {} to {} (call #{}).".format(
                row["queue_code"], "called" if action == "call" else "re-announced", row["room_name"], count
            )
        else:
            updates = {
                "start": ("serving_started_at = %s", [now]),
                "complete": ("completed_at = %s, completed_by = %s", [now, user_id]),
                "skip": ("closed_at = %s, status_note = %s", [now, note or "No-show when called"]),
                "requeue": ("queue_time = %s, closed_at = NULL, status_note = %s", [now, note or "Returned to the queue"]),
                "hold": ("status_note = %s", [note or "On hold"]),
                "resume": ("status_note = NULL", []),
                "cancel": ("closed_at = %s, status_note = %s", [now, note or "Cancelled"]),
            }[action]
            cur.execute(
                "UPDATE visits SET status = %s, " + updates[0] + " WHERE visit_id = %s AND status = %s",
                [target] + updates[1] + [visit_id, row["status"]],
            )
            if cur.rowcount != 1:
                raise QueueError("This visit was changed by someone else. Refresh and try again.")
            if action == "complete":
                cur.execute(
                    "INSERT IGNORE INTO exam_results (visit_id, status, processing_at) VALUES (%s, 'Processing', %s)",
                    (visit_id, now),
                )
            if note:
                description += " Note: " + note.rstrip(".") + "."

        activity.log(cur, actor, activity_type, description, visit_ref)
        if target in TERMINAL_STATUSES:
            _close_emergencies_for_visit(cur, visit_id, row["queue_code"], target, actor)

    schedule_reminders()
    return get_visit(visit_id)


@db.retry_on_deadlock
def change_room(visit_id, room_id, actor):
    with db.transaction() as cur:
        row = _lock_visit(cur, visit_id)
        if row["status"] not in ("Waiting", "On Hold"):
            raise QueueError("Only waiting or on-hold patients can change rooms.")
        room = cur.one("SELECT room_id, room_name FROM rooms WHERE room_id = %s AND is_active = 1", (room_id,))
        if not room:
            raise ValidationError("Choose an available room.", "roomId")
        if room["room_id"] == row["room_id"]:
            return get_visit_in(cur, visit_id)
        cur.execute(
            "UPDATE visits SET room_id = %s WHERE visit_id = %s AND status = %s",
            (room["room_id"], visit_id, row["status"]),
        )
        activity.log(
            cur, actor, "Room Changed",
            "{} moved from {} to {} (keeps its place in line).".format(row["queue_code"], row["room_name"], room["room_name"]),
            {"visitId": visit_id, "queueCode": row["queue_code"]},
        )
    schedule_reminders()
    return get_visit(visit_id)


def get_visit_in(cur, visit_id):
    return visit_json(_visit_row(cur, visit_id))


# --- Reminders -----------------------------------------------------------------------

def schedule_reminders():
    """Queue one SMS for each opted-in patient who now has REMINDER_AHEAD or fewer
    patients ahead in their room. Patients who registered with that few ahead
    are skipped: they get the 'please proceed' SMS when called."""
    limit = Config.REMINDER_AHEAD
    if limit <= 0:
        return 0
    now = clock.now()
    queued = 0
    with db.transaction() as cur:
        rows = cur.all(
            """
            SELECT v.visit_id, v.queue_code, v.room_id, r.room_name, v.priority, v.queue_time,
                   v.sms_opt_in, v.ahead_at_registration, v.reminder_queued_at, p.mobile_no
            FROM visits v
            JOIN patients p ON p.patient_id = v.patient_id
            JOIN rooms r ON r.room_id = v.room_id
            WHERE v.status = 'Waiting'
            """
        )
        by_room = {}
        for row in rows:
            by_room.setdefault(row["room_id"], []).append(row)
        for room_rows in by_room.values():
            for ahead, (visit, _) in enumerate(sort_waiting(room_rows, now)):
                if ahead > limit:
                    break
                if (
                    not visit["sms_opt_in"]
                    or not visit["mobile_no"]
                    or visit["reminder_queued_at"] is not None
                    or int(visit["ahead_at_registration"]) <= limit
                ):
                    continue
                if outbox.enqueue(
                    cur, "Queue Reminder", visit["mobile_no"],
                    sms.reminder_message(visit["queue_code"], ahead, visit["room_name"]),
                    visit_id=visit["visit_id"], dedupe_key="reminder:{}".format(visit["visit_id"]),
                ):
                    queued += 1
                cur.execute(
                    "UPDATE visits SET reminder_queued_at = %s WHERE visit_id = %s AND reminder_queued_at IS NULL",
                    (now, visit["visit_id"]),
                )
    return queued


# --- Emergencies -------------------------------------------------------------------------

def _activate_emergency(cur, room_id, actor, trigger_visit_id=None):
    """Open an emergency case (room_id None = whole department) and notify waiting patients.

    Returns (emergency_id, created)."""
    cur.one("SELECT lock_name FROM app_locks WHERE lock_name = 'emergency' FOR UPDATE")
    now = clock.now()
    if room_id is None:
        existing = cur.one(
            "SELECT emergency_id FROM emergency_cases WHERE deactivated_at IS NULL AND room_id IS NULL LIMIT 1"
        )
        if existing:
            return existing["emergency_id"], False
    cur.execute(
        """
        INSERT INTO emergency_cases (room_id, trigger_visit_id, activated_at, activated_by)
        VALUES (%s, %s, %s, %s)
        """,
        (room_id, trigger_visit_id, now, actor.get("userId")),
    )
    emergency_id = cur.lastrowid
    room_name = None
    if room_id is not None:
        room_name = cur.scalar("SELECT room_name FROM rooms WHERE room_id = %s", (room_id,))
    scope = room_name or "the whole department"
    activity.log(cur, actor, "Emergency Activated", "Emergency case opened for {}.".format(scope))

    # One delay notice per waiting visit, ever (dedupe key), so repeated emergencies do not spam.
    sql = """
        SELECT v.visit_id, v.queue_code, p.mobile_no, r.room_name
        FROM visits v
        JOIN patients p ON p.patient_id = v.patient_id
        JOIN rooms r ON r.room_id = v.room_id
        WHERE v.status IN ('Waiting', 'On Hold') AND v.priority <> 'Emergency'
          AND v.sms_opt_in = 1 AND p.mobile_no IS NOT NULL
    """
    params = []
    if room_id is not None:
        sql += " AND v.room_id = %s"
        params.append(room_id)
    for visit in cur.all(sql, params):
        outbox.enqueue(
            cur, "Emergency Notice", visit["mobile_no"],
            sms.emergency_message(visit["queue_code"], room_name),
            visit_id=visit["visit_id"], dedupe_key="emergency:{}".format(visit["visit_id"]),
            created_by=actor.get("userId"),
        )
    return emergency_id, True


@db.retry_on_deadlock
def activate_emergency(room_id, actor):
    with db.transaction() as cur:
        if room_id is not None and not cur.one("SELECT room_id FROM rooms WHERE room_id = %s", (room_id,)):
            raise ValidationError("Room not found.", "roomId")
        emergency_id, created = _activate_emergency(cur, room_id, actor)
    return emergency_id, created


@db.retry_on_deadlock
def end_emergency(emergency_id, actor, reason="Ended by staff"):
    with db.transaction() as cur:
        row = cur.one(
            """
            SELECT e.emergency_id, e.room_id, r.room_name FROM emergency_cases e
            LEFT JOIN rooms r ON r.room_id = e.room_id
            WHERE e.emergency_id = %s AND e.deactivated_at IS NULL FOR UPDATE
            """,
            (emergency_id,),
        )
        if not row:
            raise QueueError("That emergency is already closed.")
        cur.execute(
            """
            UPDATE emergency_cases SET deactivated_at = %s, deactivated_by = %s, end_reason = %s
            WHERE emergency_id = %s AND deactivated_at IS NULL
            """,
            (clock.now(), actor.get("userId"), reason, emergency_id),
        )
        activity.log(
            cur, actor, "Emergency Ended",
            "Emergency case for {} ended.".format(row["room_name"] or "the whole department"),
        )
    return True


def _close_emergencies_for_visit(cur, visit_id, queue_code, status, actor):
    cases = cur.all(
        "SELECT emergency_id FROM emergency_cases WHERE trigger_visit_id = %s AND deactivated_at IS NULL",
        (visit_id,),
    )
    for case in cases:
        cur.execute(
            """
            UPDATE emergency_cases SET deactivated_at = %s, deactivated_by = %s, end_reason = %s
            WHERE emergency_id = %s AND deactivated_at IS NULL
            """,
            (clock.now(), actor.get("userId"), "Emergency patient {} {}".format(queue_code, status.lower()), case["emergency_id"]),
        )
        activity.log(
            cur, actor, "Emergency Ended",
            "Emergency case closed automatically: {} {}.".format(queue_code, status.lower()),
            {"visitId": visit_id, "queueCode": queue_code},
        )


def open_emergencies(cur=None):
    sql = """
        SELECT e.emergency_id, e.room_id, r.room_name, e.activated_at, v.queue_code AS trigger_code,
               COALESCE(v.service_id, r.default_service_id) AS service_id,
               COALESCE(trigger_service.service_name, default_service.service_name) AS service_name
        FROM emergency_cases e
        LEFT JOIN rooms r ON r.room_id = e.room_id
        LEFT JOIN visits v ON v.visit_id = e.trigger_visit_id
        LEFT JOIN services trigger_service ON trigger_service.service_id = v.service_id
        LEFT JOIN services default_service ON default_service.service_id = r.default_service_id
        WHERE e.deactivated_at IS NULL
        ORDER BY e.activated_at
    """
    rows = cur.all(sql) if cur else db.query(sql)
    return [
        {
            "emergencyId": row["emergency_id"],
            "roomId": row["room_id"],
            "roomName": row["room_name"],
            "scope": "Room" if row["room_id"] is not None else "Department",
            "triggerQueueCode": row["trigger_code"],
            "serviceId": row["service_id"],
            "serviceName": row["service_name"],
            "activatedAt": clock.iso(row["activated_at"]),
        }
        for row in rows
    ]


# --- Housekeeping (run by the background worker) ----------------------------------------

def close_stale_visits():
    """Cancel visits left unfinished for STALE_VISIT_HOURS (forgotten at closing time).
    Visits being served are left for a person to finish."""
    hours = Config.STALE_VISIT_HOURS
    if hours <= 0:
        return 0
    now = clock.now()
    cutoff = now - timedelta(hours=hours)
    closed = 0
    with db.transaction() as cur:
        rows = cur.all(
            """
            SELECT visit_id, queue_code, status FROM visits
            WHERE status IN ('Waiting', 'On Hold', 'Called') AND registered_at < %s
            FOR UPDATE
            """,
            (cutoff,),
        )
        for row in rows:
            cur.execute(
                """
                UPDATE visits SET status = 'Cancelled', closed_at = %s, status_note = %s
                WHERE visit_id = %s AND status = %s
                """,
                (now, "Closed automatically: not served within {} hours".format(hours), row["visit_id"], row["status"]),
            )
            if cur.rowcount == 1:
                closed += 1
                activity.log(
                    cur, activity.SYSTEM_ACTOR, "Visit Auto-closed",
                    "{} was {} for over {} hours and was closed.".format(row["queue_code"], row["status"], hours),
                    {"visitId": row["visit_id"], "queueCode": row["queue_code"]},
                )
                _close_emergencies_for_visit(cur, row["visit_id"], row["queue_code"], "Cancelled", activity.SYSTEM_ACTOR)
    return closed


# --- Read models for the dashboard and the public display --------------------------------

def _active_rows(cur):
    return cur.all(
        "SELECT " + VISIT_COLUMNS + " FROM v_visit_details WHERE status IN ('Waiting', 'On Hold', 'Called', 'Serving')"
    )


def _build_rooms(cur, now):
    rows = _active_rows(cur)
    rooms = _rooms(cur)
    known = {room["room_id"] for room in rooms}
    for row in rows:  # a deactivated room that still has patients stays visible
        if row["room_id"] not in known:
            known.add(row["room_id"])
            rooms.append({"room_id": row["room_id"], "room_name": row["room_name"], "display_order": 999, "is_active": 0})
    board = []
    for room in rooms:
        room_rows = [row for row in rows if row["room_id"] == room["room_id"]]
        current = [row for row in room_rows if row["status"] in ("Called", "Serving")]
        current.sort(key=lambda row: clock.to_datetime(row["last_called_at"]) or now, reverse=True)
        waiting = sort_waiting([row for row in room_rows if row["status"] == "Waiting"], now)
        on_hold = sorted(
            (row for row in room_rows if row["status"] == "On Hold"),
            key=lambda row: clock.to_datetime(row["queue_time"]),
        )
        board.append({"room": room, "current": current, "waiting": waiting, "onHold": on_hold})
    return board


def dashboard(room_id=None):
    now = clock.now()
    with db.transaction() as cur:
        board = _build_rooms(cur, now)
        emergencies = open_emergencies(cur)
        today_rows = cur.all(
            "SELECT status, registered_at, first_called_at FROM visits WHERE visit_date = %s",
            (now.date(),),
        )
    rooms_json, visits_json = [], []
    for entry in board:
        room = entry["room"]
        current = [visit_json(row, now) for row in entry["current"]]
        waiting = [visit_json(row, now, position=index + 1, aged=aged) for index, (row, aged) in enumerate(entry["waiting"])]
        on_hold = [visit_json(row, now) for row in entry["onHold"]]
        emergency = any(case["roomId"] in (None, room["room_id"]) for case in emergencies)
        rooms_json.append(
            {
                "roomId": room["room_id"],
                "roomName": room["room_name"],
                "isActive": bool(room["is_active"]),
                "nowServing": current[0] if current else None,
                "waitingCount": len(waiting),
                "onHoldCount": len(on_hold),
                "emergency": emergency,
            }
        )
        if room_id is None or room["room_id"] == room_id:
            visits_json.extend(current + waiting + on_hold)

    waits = [
        _minutes_between(row["registered_at"], row["first_called_at"])
        for row in today_rows
        if row["first_called_at"]
    ]
    stats = {
        "registeredToday": len(today_rows),
        "completedToday": sum(1 for row in today_rows if row["status"] == "Completed"),
        "noShowToday": sum(1 for row in today_rows if row["status"] == "Skipped"),
        "waitingNow": sum(room["waitingCount"] for room in rooms_json),
        "inRoomNow": sum(1 for room in rooms_json if room["nowServing"]),
        "avgWaitMinutesToday": round(sum(waits) / len(waits), 1) if waits else None,
    }
    return {
        "serverTime": clock.iso(now),
        "rooms": rooms_json,
        "visits": visits_json,
        "emergencies": emergencies,
        "stats": stats,
        "settings": {"agingMinutes": Config.AGING_MINUTES, "reminderAhead": Config.REMINDER_AHEAD},
    }


def display():
    """Public waiting-area data: queue codes and room names only, never patient details."""
    now = clock.now()
    with db.transaction() as cur:
        board = _build_rooms(cur, now)
        emergencies = open_emergencies(cur)
        services = cur.all(
            "SELECT service_id, service_name FROM services WHERE is_active = 1 ORDER BY service_id, service_name"
        )
    rooms = []
    waiting_queues = []
    for entry in board:
        room = entry["room"]
        if not room["is_active"] and not entry["current"] and not entry["waiting"]:
            continue
        current = entry["current"][0] if entry["current"] else None
        rooms.append(
            {
                "roomId": room["room_id"],
                "roomName": room["room_name"],
                "nowServing": {
                    "queueCode": current["queue_code"],
                    "status": current["status"],
                    "announceKey": "{}:{}".format(current["visit_id"], int(current["call_count"] or 0)),
                    "lastCalledAt": clock.iso(current["last_called_at"]),
                }
                if current
                else None,
                "next": [row["queue_code"] for row, _ in entry["waiting"][:3]],
                "waitingCount": len(entry["waiting"]),
                # Department-wide emergencies show as the banner; cards flag only their own room.
                "emergency": any(case["roomId"] == room["room_id"] for case in emergencies),
            }
        )
        if entry["waiting"]:
            waiting_queues.append(
                {
                    "roomId": room["room_id"],
                    "roomName": room["room_name"],
                    "patients": [
                        {
                            "queueCode": row["queue_code"],
                            "serviceName": row["service_name"],
                            "roomName": room["room_name"],
                            "position": position,
                        }
                        for position, (row, _) in enumerate(entry["waiting"][:3], start=1)
                    ],
                }
            )

    department_emergency = any(case["roomId"] is None for case in emergencies)
    service_emergency_cases = {}
    for case in emergencies:
        if case["serviceId"] is None:
            continue
        service_emergency_cases.setdefault(case["serviceId"], []).append(case)

    service_statuses = []
    for service in services:
        service_rooms = [
            entry for entry in board
            if entry["room"].get("default_service_id") == service["service_id"] and entry["room"]["is_active"]
        ]
        if department_emergency or service["service_id"] in service_emergency_cases:
            status = "EMERGENCY IN PROGRESS"
        elif not service_rooms:
            status = "TEMPORARILY UNAVAILABLE"
        elif all(entry["current"] for entry in service_rooms):
            status = "IN SERVICE"
        else:
            status = "AVAILABLE"
        service_statuses.append(
            {
                "serviceId": service["service_id"],
                "serviceName": service["service_name"],
                "status": status,
            }
        )

    service_notices = []
    for service_id, cases in sorted(service_emergency_cases.items()):
        service_notices.append(
            {
                "serviceId": service_id,
                "serviceName": cases[0]["serviceName"],
                "activeCases": len(cases),
                "roomNames": sorted({case["roomName"] for case in cases if case["roomName"]}),
            }
        )
    return {
        "serverTime": clock.iso(now),
        "hospitalName": Config.HOSPITAL_NAME,
        "departmentName": Config.DEPARTMENT_NAME,
        "rooms": rooms,
        "waitingQueues": waiting_queues,
        "serviceStatuses": service_statuses,
        "emergency": {
            "department": department_emergency,
            "rooms": sorted({case["roomName"] for case in emergencies if case["roomName"]}),
            "services": service_notices,
        },
    }


def list_visits(day, search=None, status=None):
    """Patients page: every visit of one day, newest number last."""
    sql = "SELECT " + VISIT_COLUMNS + " FROM v_visit_details WHERE visit_date = %s"
    params = [day]
    if status:
        sql += " AND status = %s"
        params.append(status)
    if search:
        like = like_pattern(search)
        sql += (
            " AND (patient_name LIKE %s ESCAPE '!' OR queue_code LIKE %s ESCAPE '!'"
            " OR hospital_no LIKE %s ESCAPE '!' OR service_name LIKE %s ESCAPE '!'"
            " OR room_name LIKE %s ESCAPE '!')"
        )
        params.extend([like] * 5)
    sql += " ORDER BY queue_no"
    now = clock.now()
    return [visit_json(row, now) for row in db.query(sql, params)]


def like_pattern(text):
    escaped = text.replace("!", "!!").replace("%", "!%").replace("_", "!_")
    return "%" + escaped + "%"
