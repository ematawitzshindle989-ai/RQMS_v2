"""JSON API used by the pages. Every POST/PUT/DELETE needs the X-CSRF-Token header."""

import re

from flask import Blueprint, jsonify, request, session

from config import Config
from rqms import accounts, activity, clock, db, outbox, queue, reports, results, security, sms, sms_worker
from rqms import validation as v
from rqms.security import api_admin_required, api_login_required

api = Blueprint("api", __name__, url_prefix="/api")

PRIORITY_REASONS = ("Senior citizen", "Person with disability", "Pregnant", "Other")


def ok(**data):
    data["success"] = True
    return jsonify(data)


def body():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise v.ValidationError("Send the request as a JSON object.")
    return data


def actor():
    return security.actor()


# --- Authentication ---------------------------------------------------------------------

@api.route("/login", methods=["POST"])
def login():
    data = body()
    username = data.get("username")
    password = data.get("password")
    if not isinstance(username, str) or not isinstance(password, str) or not username.strip() or not password:
        raise v.ValidationError("Enter your username and password.")
    user, message = security.attempt_login(username, password)
    if not user:
        return jsonify({"success": False, "code": "login_failed", "message": message}), 401
    security.start_session(user)
    return ok(
        user={key: user[key] for key in ("userId", "username", "fullName", "role")},
        mustChangePassword=user["mustChangePassword"],
        csrfToken=session["csrf"],
        next="/change-password" if user["mustChangePassword"] else "/dashboard",
    )


@api.route("/logout", methods=["POST"])
def logout():
    security.end_session()
    return ok()


@api.route("/session")
def session_info():
    user = security.current_user()
    if not user:
        return ok(authenticated=False)
    return ok(
        authenticated=True,
        user={key: user[key] for key in ("userId", "username", "fullName", "role", "mustChangePassword")},
    )


@api.route("/account/password", methods=["POST"])
@api_login_required(allow_password_change=True)
def change_password():
    data = body()
    user = security.current_user()
    new_version = security.change_password(user, data.get("currentPassword"), data.get("newPassword"))
    session["sv"] = new_version  # keep this session; every other session of this user ends
    return ok(message="Password changed.", next="/dashboard")


@api.route("/health")
@api_login_required
def health():
    db_ok, db_message = db.check_schema()
    worker = sms_worker.current()
    return ok(
        database={"ok": db_ok, "message": db_message},
        sms=worker.status() if worker else {"mode": Config.SMS_MODE, "running": False},
    )


# --- Queue -------------------------------------------------------------------------------

@api.route("/catalog")
@api_login_required
def catalog():
    data = accounts.catalog()
    data["priorityReasons"] = PRIORITY_REASONS
    return ok(**data)


@api.route("/queue")
@api_login_required
def queue_board():
    room_id = v.integer(request.args.get("roomId"), "roomId", "Room", required=False)
    return ok(**queue.dashboard(room_id))


def _registration_fields(data):
    priority = v.choice(data.get("priority", "Regular"), "priority", "Priority", queue.PRIORITIES)
    reason = v.text(data.get("priorityReason"), "priorityReason", "Priority reason", 60, required=False)
    if priority == "Priority" and not reason:
        raise v.ValidationError("Choose why the patient has priority.", "priorityReason")
    if priority != "Priority":
        reason = None if priority == "Regular" else reason

    hospital_no = v.text(data.get("hospitalNo"), "hospitalNo", "Hospital number", 30, required=False)
    if hospital_no and not re.fullmatch(r"[A-Za-z0-9/\-]+", hospital_no):
        raise v.ValidationError("Hospital number may contain letters, digits, '-' and '/' only.", "hospitalNo")

    birth_date = v.iso_date(data.get("birthDate"), "birthDate", "Birth date", required=False)
    if birth_date and (birth_date > clock.today() or birth_date.year < 1900):
        raise v.ValidationError("Birth date is not valid.", "birthDate")

    sms_opt_in = data.get("smsOptIn", False)
    sms_opt_in = v.boolean(sms_opt_in, "smsOptIn", "SMS consent")
    raw_mobile = data.get("mobileNo")
    mobile = v.ph_mobile(raw_mobile) if isinstance(raw_mobile, str) and raw_mobile.strip() else None
    if sms_opt_in and not mobile:
        raise v.ValidationError("Enter a mobile number to send SMS updates.", "mobileNo")

    return {
        "patientName": v.person_name(data.get("patientName")),
        "hospitalNo": hospital_no.upper() if hospital_no else None,
        "birthDate": birth_date,
        "mobileNo": mobile,
        "smsOptIn": sms_opt_in,
        "serviceId": v.integer(data.get("serviceId"), "serviceId", "Service"),
        "roomId": v.integer(data.get("roomId"), "roomId", "Room"),
        "priority": priority,
        "priorityReason": reason,
    }


@api.route("/visits", methods=["POST"])
@api_login_required
def register_visit():
    visit = queue.register(_registration_fields(body()), actor())
    return ok(visit=visit, ticketUrl="/print/ticket/{}".format(visit["visitId"])), 201


@api.route("/visits")
@api_login_required
def list_visits():
    day = v.iso_date(request.args.get("date"), "date", "Date", required=False) or clock.today()
    search = v.text(request.args.get("search"), "search", "Search", 100, required=False)
    status = request.args.get("status") or None
    if status:
        v.choice(status, "status", "Status", queue.ALL_STATUSES)
    return ok(date=day.isoformat(), visits=queue.list_visits(day, search, status))


@api.route("/visits/<int:visit_id>")
@api_login_required
def get_visit(visit_id):
    return ok(visit=queue.get_visit(visit_id))


@api.route("/visits/<int:visit_id>/<action>", methods=["POST"])
@api_login_required
def visit_action(visit_id, action):
    if action not in queue.ACTIONS:
        return jsonify({"success": False, "code": "not_found", "message": "Unknown action."}), 404
    data = request.get_json(silent=True) or {}
    note = v.text(data.get("note"), "note", "Note", 120, required=False) if isinstance(data, dict) else None
    visit = queue.apply_action(visit_id, action, actor(), note)
    return ok(visit=visit)


@api.route("/visits/<int:visit_id>/room", methods=["POST"])
@api_login_required
def change_room(visit_id):
    room_id = v.integer(body().get("roomId"), "roomId", "Room")
    return ok(visit=queue.change_room(visit_id, room_id, actor()))


@api.route("/rooms/<int:room_id>/call-next", methods=["POST"])
@api_login_required
def call_next(room_id):
    return ok(visit=queue.call_next(room_id, actor()))


# --- Emergencies --------------------------------------------------------------------------

@api.route("/emergencies")
@api_login_required
def list_emergencies():
    return ok(emergencies=queue.open_emergencies())


@api.route("/emergencies", methods=["POST"])
@api_login_required
def start_emergency():
    room_id = v.integer(body().get("roomId"), "roomId", "Room", required=False)
    emergency_id, created = queue.activate_emergency(room_id, actor())
    return ok(emergencyId=emergency_id, created=created, emergencies=queue.open_emergencies())


@api.route("/emergencies/<int:emergency_id>/end", methods=["POST"])
@api_login_required
def end_emergency(emergency_id):
    queue.end_emergency(emergency_id, actor())
    return ok(emergencies=queue.open_emergencies())


# --- Public display -----------------------------------------------------------------------

@api.route("/display")
def display():
    return ok(**queue.display())


# --- Results -----------------------------------------------------------------------------

@api.route("/results")
@api_login_required
def list_results():
    status = request.args.get("status") or None
    if status:
        v.choice(status, "status", "Result status", results.RESULT_STATUSES)
    search = v.text(request.args.get("search"), "search", "Search", 100, required=False)
    days = v.integer(request.args.get("days") or 30, "days", "Days")
    return ok(**results.list_results(status, search, min(days, 366)))


@api.route("/results/<int:visit_id>/ready", methods=["POST"])
@api_login_required
def result_ready(visit_id):
    data = request.get_json(silent=True) or {}
    notify = bool(data.get("notify", True)) if isinstance(data, dict) else True
    return ok(**results.mark_ready(visit_id, notify, actor()))


@api.route("/results/<int:visit_id>/notify", methods=["POST"])
@api_login_required
def result_notify(visit_id):
    return ok(**results.notify(visit_id, actor()))


@api.route("/results/<int:visit_id>/release", methods=["POST"])
@api_login_required
def result_release(visit_id):
    data = body()
    claimed_by = v.person_name(data.get("claimedBy"), "claimedBy", "Claimed by")
    verification = v.choice(data.get("verification"), "verification", "Verification", results.VERIFICATIONS)
    remarks = v.text(data.get("remarks"), "remarks", "Remarks", 255, required=False)
    outcome = results.release(visit_id, claimed_by, verification, data.get("claimCode"), remarks, actor())
    outcome["slipUrl"] = "/print/release/{}".format(visit_id)
    return ok(**outcome)


# --- Reports -------------------------------------------------------------------------------

@api.route("/reports/daily")
@api_login_required
def daily_report():
    day = v.iso_date(request.args.get("date"), "date", "Date", required=False) or clock.today()
    return ok(**reports.daily(day))


@api.route("/admin/reports/monthly")
@api_admin_required
def monthly_report():
    today = clock.today()
    year = v.integer(request.args.get("year") or today.year, "year", "Year", minimum=2000)
    month = v.integer(request.args.get("month") or today.month, "month", "Month")
    if month > 12 or year > 2100:
        raise v.ValidationError("Choose a valid month and year.")
    status = request.args.get("status") or None
    if status and status != "All":
        v.choice(status, "status", "Status", queue.ALL_STATUSES)
    else:
        status = None
    search = v.text(request.args.get("search"), "search", "Search", 100, required=False)
    return ok(**reports.monthly(year, month, status, search))


# --- Administration --------------------------------------------------------------------------

@api.route("/admin/accounts")
@api_admin_required
def admin_accounts():
    return ok(accounts=accounts.list_accounts())


@api.route("/admin/accounts", methods=["POST"])
@api_admin_required
def admin_create_account():
    data = body()
    username = v.username(data.get("username"))
    full_name = v.person_name(data.get("fullName"), "fullName", "Full name")
    password = v.new_password(data.get("password"), username, "password")
    user_id = accounts.create_staff(username, full_name, password, actor())
    return ok(userId=user_id), 201


@api.route("/admin/accounts/<int:user_id>", methods=["PUT"])
@api_admin_required
def admin_update_account(user_id):
    data = body()
    accounts.update_staff(
        user_id,
        v.username(data.get("username")),
        v.person_name(data.get("fullName"), "fullName", "Full name"),
        actor(),
    )
    return ok()


@api.route("/admin/accounts/<int:user_id>/password", methods=["POST"])
@api_admin_required
def admin_reset_password(user_id):
    password = v.new_password(body().get("password"), None, "password")
    accounts.reset_password(user_id, password, actor())
    return ok(message="Temporary password set. The user must change it at next login.")


@api.route("/admin/accounts/<int:user_id>/status", methods=["POST"])
@api_admin_required
def admin_set_status(user_id):
    accounts.set_active(user_id, v.boolean(body().get("isActive"), "isActive", "Active"), actor())
    return ok()


@api.route("/admin/accounts/<int:user_id>/unlock", methods=["POST"])
@api_admin_required
def admin_unlock(user_id):
    accounts.unlock(user_id, actor())
    return ok()


@api.route("/admin/accounts/<int:user_id>", methods=["DELETE"])
@api_admin_required
def admin_delete_account(user_id):
    accounts.delete_staff(user_id, actor())
    return ok()


@api.route("/admin/assignments")
@api_admin_required
def admin_assignments():
    day = v.iso_date(request.args.get("date"), "date", "Date", required=False)
    return ok(assignments=accounts.list_assignments(day), shifts=accounts.shift_names())


@api.route("/admin/assignments", methods=["POST"])
@api_admin_required
def admin_save_assignment():
    data = body()
    accounts.save_assignment(
        v.iso_date(data.get("date"), "date", "Date"),
        v.text(data.get("shift"), "shift", "Shift", 40),
        v.integer(data.get("userId"), "userId", "Staff member"),
        v.integer(data.get("roomId"), "roomId", "Room", required=False),
        actor(),
    )
    return ok(assignments=accounts.list_assignments())


@api.route("/admin/assignments/<int:assignment_id>", methods=["DELETE"])
@api_admin_required
def admin_delete_assignment(assignment_id):
    accounts.delete_assignment(assignment_id, actor())
    return ok()


@api.route("/admin/activity")
@api_admin_required
def admin_activity():
    activity_type = request.args.get("type") or None
    if activity_type:
        v.choice(activity_type, "type", "Activity type", activity.ACTIVITY_TYPES)
    return ok(
        logs=accounts.activity_logs(
            user_id=v.integer(request.args.get("userId"), "userId", "Staff", required=False),
            day=v.iso_date(request.args.get("date"), "date", "Date", required=False),
            activity_type=activity_type,
            shift=v.text(request.args.get("shift"), "shift", "Shift", 40, required=False),
        ),
        activityTypes=activity.ACTIVITY_TYPES,
    )


@api.route("/admin/auth-events")
@api_admin_required
def admin_auth_events():
    return ok(events=accounts.auth_events())


@api.route("/admin/catalog")
@api_admin_required
def admin_catalog():
    return ok(**accounts.catalog(include_inactive=True))


@api.route("/admin/services", methods=["POST"])
@api_admin_required
def admin_save_service():
    data = body()
    accounts.save_service(
        v.integer(data.get("serviceId"), "serviceId", "Service", required=False),
        v.text(data.get("serviceName"), "serviceName", "Service name", 50),
        v.boolean(data.get("isActive", True), "isActive", "Active"),
        actor(),
    )
    return ok(**accounts.catalog(include_inactive=True))


@api.route("/admin/rooms", methods=["POST"])
@api_admin_required
def admin_save_room():
    data = body()
    order = v.integer(data.get("displayOrder", 0), "displayOrder", "Display order", minimum=0)
    accounts.save_room(
        v.integer(data.get("roomId"), "roomId", "Room", required=False),
        v.text(data.get("roomName"), "roomName", "Room name", 50),
        v.integer(data.get("defaultServiceId"), "defaultServiceId", "Default service", required=False),
        order,
        v.boolean(data.get("isActive", True), "isActive", "Active"),
        actor(),
    )
    return ok(**accounts.catalog(include_inactive=True))


@api.route("/admin/sms")
@api_admin_required
def admin_sms():
    status = request.args.get("status") or None
    if status:
        v.choice(status, "status", "Status", ("Queued", "Sending", "Sent", "Simulated", "Failed", "Cancelled"))
    worker = sms_worker.current()
    rows = outbox.recent(150, status)
    return ok(
        mode=Config.SMS_MODE,
        worker=worker.status() if worker else {"running": False, "mode": Config.SMS_MODE},
        messages=[
            {
                "smsId": row["sms_id"],
                "queueCode": row["queue_code"] or "",
                "recipient": v.mask_mobile(row["recipient"]) or row["recipient"],
                "messageType": row["message_type"],
                "message": row["message"],
                "status": row["status"],
                "attempts": row["attempts"],
                "lastError": row["last_error"] or "",
                "createdAt": clock.iso(row["created_at"]),
                "sentAt": clock.iso(row["sent_at"]),
            }
            for row in rows
        ],
    )


@api.route("/admin/sms/<int:sms_id>/retry", methods=["POST"])
@api_admin_required
def admin_sms_retry(sms_id):
    if not outbox.retry(sms_id):
        raise queue.QueueError("Only failed or cancelled messages can be retried.")
    with db.transaction() as cur:
        activity.log(cur, actor(), "SMS Retried", "SMS #{} put back in the queue.".format(sms_id))
    return ok()


@api.route("/admin/sms/test", methods=["POST"])
@api_admin_required
def admin_sms_test():
    mobile = v.ph_mobile(body().get("mobileNo"))
    with db.transaction() as cur:
        outbox.enqueue(cur, "Test Message", mobile, sms.test_message(), created_by=actor().get("userId"))
        activity.log(cur, actor(), "SMS Queued", "Test SMS queued to {}.".format(v.mask_mobile(mobile)))
    return ok(message="Test SMS queued. Watch its status in the list below.")
