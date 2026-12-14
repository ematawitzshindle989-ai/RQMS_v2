"""Result release: Processing -> Ready for Release -> Released (claimed)."""

import hmac
from datetime import timedelta

from rqms import activity, clock, db, outbox, sms
from rqms.queue import QueueError, like_pattern
from rqms.validation import ValidationError

RESULT_STATUSES = ("Processing", "Ready for Release", "Released")
VERIFICATIONS = ("Claim code", "Valid ID")


def _sms_status_by_visit(cur, visit_ids):
    if not visit_ids:
        return {}
    placeholders = ", ".join(["%s"] * len(visit_ids))
    rows = cur.all(
        "SELECT visit_id, status FROM sms_outbox WHERE message_type = 'Result Ready' AND visit_id IN ("
        + placeholders + ") ORDER BY sms_id",
        list(visit_ids),
    )
    return {row["visit_id"]: row["status"] for row in rows}


def list_results(status=None, search=None, days=30):
    cutoff = clock.now() - timedelta(days=days)
    sql = """
        SELECT er.visit_id, er.status, er.processing_at, er.ready_at, er.released_at,
               er.released_to, er.release_verification,
               d.queue_code, d.patient_name, d.hospital_no, d.service_name, d.room_name,
               d.completed_at, d.sms_opt_in, d.mobile_no, d.visit_date
        FROM exam_results er
        JOIN v_visit_details d ON d.visit_id = er.visit_id
        WHERE (er.processing_at >= %s OR er.status <> 'Released')
    """
    params = [cutoff]
    if status:
        sql += " AND er.status = %s"
        params.append(status)
    if search:
        like = like_pattern(search)
        sql += " AND (d.patient_name LIKE %s ESCAPE '!' OR d.queue_code LIKE %s ESCAPE '!' OR d.hospital_no LIKE %s ESCAPE '!')"
        params.extend([like] * 3)
    sql += """
        ORDER BY CASE er.status WHEN 'Ready for Release' THEN 0 WHEN 'Processing' THEN 1 ELSE 2 END,
                 er.processing_at DESC
        LIMIT 500
    """
    with db.transaction() as cur:
        rows = cur.all(sql, params)
        sms_status = _sms_status_by_visit(cur, [row["visit_id"] for row in rows])
        count_rows = cur.all(
            """
            SELECT status, COUNT(*) AS total FROM exam_results
            WHERE processing_at >= %s OR status <> 'Released'
            GROUP BY status
            """,
            (cutoff,),
        )
    counts = {name: 0 for name in RESULT_STATUSES}
    for row in count_rows:
        counts[row["status"]] = int(row["total"])
    items = []
    for row in rows:
        can_sms = bool(row["sms_opt_in"] and row["mobile_no"])
        sms_state = sms_status.get(row["visit_id"])
        items.append(
            {
                "visitId": row["visit_id"],
                "queueCode": row["queue_code"],
                "visitDate": clock.iso(row["visit_date"]),
                "patientName": row["patient_name"],
                "hospitalNo": row["hospital_no"] or "",
                "serviceName": row["service_name"],
                "roomName": row["room_name"],
                "completedAt": clock.iso(row["completed_at"]),
                "resultStatus": row["status"],
                "readyAt": clock.iso(row["ready_at"]),
                "releasedAt": clock.iso(row["released_at"]),
                "releasedTo": row["released_to"] or "",
                "releaseVerification": row["release_verification"] or "",
                "smsAvailable": can_sms,
                "smsStatus": sms_state or ("Not sent" if can_sms else "No SMS"),
                "canNotify": can_sms and row["status"] == "Ready for Release" and sms_state in (None, "Failed", "Cancelled"),
            }
        )
    return {"results": items, "counts": counts, "days": days}


def _result_row(cur, visit_id):
    return cur.one(
        """
        SELECT er.visit_id, er.status, v.queue_code, v.claim_code, v.sms_opt_in, p.mobile_no, p.full_name
        FROM exam_results er
        JOIN visits v ON v.visit_id = er.visit_id
        JOIN patients p ON p.patient_id = v.patient_id
        WHERE er.visit_id = %s FOR UPDATE
        """,
        (visit_id,),
    )


def _queue_result_sms(cur, row, actor):
    if not (row["sms_opt_in"] and row["mobile_no"]):
        return "No SMS"
    existing = cur.one(
        "SELECT sms_id, status FROM sms_outbox WHERE dedupe_key = %s", ("result:{}".format(row["visit_id"]),)
    )
    if existing:
        if existing["status"] in ("Failed", "Cancelled"):  # send again after a failure
            cur.execute(
                """
                UPDATE sms_outbox SET status = 'Queued', attempts = 0, next_attempt_at = %s, last_error = NULL
                WHERE sms_id = %s
                """,
                (clock.now(), existing["sms_id"]),
            )
            return "Queued"
        return existing["status"]
    outbox.enqueue(
        cur, "Result Ready", row["mobile_no"], sms.result_ready_message(row["queue_code"]),
        visit_id=row["visit_id"], dedupe_key="result:{}".format(row["visit_id"]), created_by=actor.get("userId"),
    )
    activity.log(cur, actor, "SMS Queued", "Result-ready SMS queued for {}.".format(row["queue_code"]),
                 {"visitId": row["visit_id"], "queueCode": row["queue_code"]})
    return "Queued"


@db.retry_on_deadlock
def mark_ready(visit_id, notify, actor):
    with db.transaction() as cur:
        row = _result_row(cur, visit_id)
        if not row:
            raise QueueError("No result record for this visit. Complete the exam first.", 404)
        if row["status"] != "Processing":
            raise QueueError("{} is already {}.".format(row["queue_code"], row["status"]))
        cur.execute(
            """
            UPDATE exam_results SET status = 'Ready for Release', ready_at = %s, ready_by = %s
            WHERE visit_id = %s AND status = 'Processing'
            """,
            (clock.now(), actor.get("userId"), visit_id),
        )
        activity.log(cur, actor, "Result Ready", "Result for {} marked ready for release.".format(row["queue_code"]),
                     {"visitId": visit_id, "queueCode": row["queue_code"]})
        sms_state = _queue_result_sms(cur, row, actor) if notify else "Not sent"
    return {"visitId": visit_id, "resultStatus": "Ready for Release", "smsStatus": sms_state}


@db.retry_on_deadlock
def notify(visit_id, actor):
    with db.transaction() as cur:
        row = _result_row(cur, visit_id)
        if not row:
            raise QueueError("Result not found.", 404)
        if row["status"] != "Ready for Release":
            raise QueueError("Mark the result ready for release first.")
        if not (row["sms_opt_in"] and row["mobile_no"]):
            raise QueueError("This patient did not agree to SMS or has no mobile number.")
        state = _queue_result_sms(cur, row, actor)
    return {"visitId": visit_id, "smsStatus": state}


def normalise_claim_code(code):
    """'k7qm-2xpa ' -> 'K7QM2XPA' (ASCII letters and digits only)."""
    allowed = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
    return "".join(ch for ch in str(code or "").upper() if ch in allowed)


@db.retry_on_deadlock
def release(visit_id, claimed_by, verification, claim_code, remarks, actor):
    if verification not in VERIFICATIONS:
        raise ValidationError("Choose how the claimant was verified.", "verification")
    with db.transaction() as cur:
        row = _result_row(cur, visit_id)
        if not row:
            raise QueueError("Result not found.", 404)
        if row["status"] != "Ready for Release":
            raise QueueError("{} is {}; only results ready for release can be released.".format(row["queue_code"], row["status"]))
        if verification == "Claim code":
            if not hmac.compare_digest(normalise_claim_code(claim_code), row["claim_code"]):
                raise ValidationError("The claim code does not match this visit's ticket.", "claimCode")
        cur.execute(
            """
            UPDATE exam_results
            SET status = 'Released', released_at = %s, released_by = %s, released_to = %s,
                release_verification = %s, remarks = %s
            WHERE visit_id = %s AND status = 'Ready for Release'
            """,
            (clock.now(), actor.get("userId"), claimed_by, verification, remarks, visit_id),
        )
        activity.log(
            cur, actor, "Result Released",
            "Result for {} released to {} (verified by {}).".format(row["queue_code"], claimed_by, verification.lower()),
            {"visitId": visit_id, "queueCode": row["queue_code"]},
        )
    return {"visitId": visit_id, "resultStatus": "Released"}


def release_slip(visit_id):
    """Data for the printed result release slip."""
    with db.transaction() as cur:
        row = cur.one(
            """
            SELECT d.queue_code, d.patient_name, d.hospital_no, d.service_name, d.room_name,
                   d.visit_date, d.completed_at,
                   er.status, er.ready_at, er.released_at, er.released_to, er.release_verification,
                   er.remarks, u.full_name AS released_by_name
            FROM exam_results er
            JOIN v_visit_details d ON d.visit_id = er.visit_id
            LEFT JOIN users u ON u.user_id = er.released_by
            WHERE er.visit_id = %s
            """,
            (visit_id,),
        )
    if not row:
        raise QueueError("Result not found.", 404)
    return {
        "queueCode": row["queue_code"],
        "patientName": row["patient_name"],
        "hospitalNo": row["hospital_no"] or "",
        "serviceName": row["service_name"],
        "roomName": row["room_name"],
        "visitDate": clock.to_date(row["visit_date"]),
        "completedAt": clock.to_datetime(row["completed_at"]),
        "status": row["status"],
        "readyAt": clock.to_datetime(row["ready_at"]),
        "releasedAt": clock.to_datetime(row["released_at"]),
        "releasedTo": row["released_to"] or "",
        "verification": row["release_verification"] or "",
        "remarks": row["remarks"] or "",
        "releasedBy": row["released_by_name"] or "",
    }
