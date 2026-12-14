"""Audit trail: staff activity log and authentication events."""

from flask import has_request_context, request

from rqms import clock

ACTIVITY_TYPES = (
    "Patient Registered",
    "Patient Called",
    "Patient Re-announced",
    "Exam Started",
    "Exam Completed",
    "Marked No-show",
    "Returned to Queue",
    "Placed on Hold",
    "Resumed from Hold",
    "Visit Cancelled",
    "Room Changed",
    "Emergency Activated",
    "Emergency Ended",
    "Result Ready",
    "Result Released",
    "SMS Queued",
    "SMS Retried",
    "Visit Auto-closed",
    "Account Created",
    "Account Updated",
    "Account Deleted",
    "Password Reset",
    "Account Unlocked",
    "Assignment Saved",
    "Assignment Removed",
    "Catalog Updated",
)

SYSTEM_ACTOR = {"userId": None, "username": "system", "fullName": "RQMS (automatic)"}


def client_ip():
    if not has_request_context():
        return None
    return (request.remote_addr or "")[:45] or None


def log(cur, actor, activity_type, description, visit=None):
    """Write one audit row inside the caller's transaction.

    actor: dict with userId/username/fullName (use SYSTEM_ACTOR for automatic work).
    visit: optional dict with visitId and queueCode.
    """
    if activity_type not in ACTIVITY_TYPES:
        raise ValueError("Unknown activity type: " + activity_type)
    actor = actor or SYSTEM_ACTOR
    cur.execute(
        """
        INSERT INTO activity_logs
          (created_at, user_id, actor_username, actor_full_name, activity_type,
           description, visit_id, queue_code, ip_address)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            clock.now(),
            actor.get("userId"),
            actor.get("username", "system"),
            actor.get("fullName", "RQMS (automatic)"),
            activity_type,
            description[:255],
            visit.get("visitId") if visit else None,
            visit.get("queueCode") if visit else None,
            client_ip(),
        ),
    )


def auth_event(cur, event_type, username_attempted, user_id=None):
    agent = None
    if has_request_context():
        agent = (request.headers.get("User-Agent") or "")[:255] or None
    cur.execute(
        """
        INSERT INTO auth_events
          (created_at, user_id, username_attempted, event_type, ip_address, user_agent)
        VALUES (%s, %s, %s, %s, %s, %s)
        """,
        (clock.now(), user_id, (username_attempted or "")[:50], event_type, client_ip(), agent),
    )
