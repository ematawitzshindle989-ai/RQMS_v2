"""Administration: staff accounts, shift assignments, rooms/services and audit queries."""

from rqms import activity, clock, db
from rqms.queue import QueueError
from rqms.security import hash_password
from rqms.validation import ValidationError


def _account_json(row):
    locked_until = clock.to_datetime(row["locked_until"])
    return {
        "userId": row["user_id"],
        "username": row["username"],
        "fullName": row["full_name"],
        "role": row["role"],
        "isActive": bool(row["is_active"]),
        "mustChangePassword": bool(row["must_change_password"]),
        "locked": bool(locked_until and locked_until > clock.now()),
        "lastLoginAt": clock.iso(row["last_login_at"]),
    }


def list_accounts():
    rows = db.query(
        """
        SELECT user_id, username, full_name, role, is_active, must_change_password, locked_until, last_login_at
        FROM users ORDER BY role, full_name, username
        """
    )
    return [_account_json(row) for row in rows]


def _staff_row(cur, user_id):
    row = cur.one(
        "SELECT user_id, username, full_name, role FROM users WHERE user_id = %s FOR UPDATE", (user_id,)
    )
    if not row:
        raise QueueError("Account not found.", 404)
    if row["role"] != "Staff":
        raise QueueError("Admin accounts cannot be changed here. Each Admin changes their own password.", 403)
    return row


def _username_taken(cur, username, except_user_id=0):
    return cur.one(
        "SELECT user_id FROM users WHERE LOWER(username) = LOWER(%s) AND user_id <> %s", (username, except_user_id)
    )


def create_staff(username, full_name, temporary_password, actor):
    now = clock.now()
    with db.transaction() as cur:
        if _username_taken(cur, username):
            raise ValidationError("That username is already in use.", "username")
        cur.execute(
            """
            INSERT INTO users (username, password_hash, full_name, role, is_active, must_change_password,
                               session_version, created_at, updated_at)
            VALUES (%s, %s, %s, 'Staff', 1, 1, 1, %s, %s)
            """,
            (username, hash_password(temporary_password), full_name, now, now),
        )
        user_id = cur.lastrowid
        activity.log(cur, actor, "Account Created", "Staff account '{}' created.".format(username))
    return user_id


def update_staff(user_id, username, full_name, actor):
    with db.transaction() as cur:
        row = _staff_row(cur, user_id)
        if _username_taken(cur, username, user_id):
            raise ValidationError("That username is already in use.", "username")
        cur.execute(
            "UPDATE users SET username = %s, full_name = %s WHERE user_id = %s",
            (username, full_name, user_id),
        )
        activity.log(cur, actor, "Account Updated", "Staff account '{}' renamed/updated to '{}'.".format(row["username"], username))


def reset_password(user_id, temporary_password, actor):
    """Sets a temporary password, forces a change at next login and ends open sessions."""
    with db.transaction() as cur:
        row = _staff_row(cur, user_id)
        cur.execute(
            """
            UPDATE users SET password_hash = %s, must_change_password = 1,
                   session_version = session_version + 1, failed_login_count = 0, locked_until = NULL,
                   password_changed_at = %s
            WHERE user_id = %s
            """,
            (hash_password(temporary_password), clock.now(), user_id),
        )
        activity.log(cur, actor, "Password Reset", "Temporary password set for '{}'.".format(row["username"]))
        activity.auth_event(cur, "Password Reset", row["username"], user_id)


def set_active(user_id, is_active, actor):
    with db.transaction() as cur:
        row = _staff_row(cur, user_id)
        cur.execute(
            "UPDATE users SET is_active = %s, session_version = session_version + 1 WHERE user_id = %s",
            (1 if is_active else 0, user_id),
        )
        activity.log(
            cur, actor, "Account Updated",
            "Staff account '{}' {}.".format(row["username"], "activated" if is_active else "deactivated"),
        )


def unlock(user_id, actor):
    with db.transaction() as cur:
        row = _staff_row(cur, user_id)
        cur.execute("UPDATE users SET failed_login_count = 0, locked_until = NULL WHERE user_id = %s", (user_id,))
        activity.log(cur, actor, "Account Unlocked", "Staff account '{}' unlocked.".format(row["username"]))


def delete_staff(user_id, actor):
    with db.transaction() as cur:
        row = _staff_row(cur, user_id)
        cur.execute("DELETE FROM users WHERE user_id = %s AND role = 'Staff'", (user_id,))
        activity.log(cur, actor, "Account Deleted", "Staff account '{}' deleted; its history is kept.".format(row["username"]))


# --- Shift assignments --------------------------------------------------------------

def list_assignments(day=None):
    sql = """
        SELECT a.assignment_id, a.assignment_date, a.shift_name, a.user_id, u.username, u.full_name,
               a.room_id, r.room_name
        FROM staff_assignments a
        JOIN users u ON u.user_id = a.user_id
        LEFT JOIN rooms r ON r.room_id = a.room_id
    """
    params = []
    if day:
        sql += " WHERE a.assignment_date = %s"
        params.append(day)
    sql += " ORDER BY a.assignment_date DESC, a.shift_name, u.full_name LIMIT 300"
    return [
        {
            "assignmentId": row["assignment_id"],
            "date": clock.iso(row["assignment_date"]),
            "shift": row["shift_name"],
            "userId": row["user_id"],
            "username": row["username"],
            "fullName": row["full_name"],
            "roomId": row["room_id"],
            "roomName": row["room_name"] or "",
        }
        for row in db.query(sql, params)
    ]


def save_assignment(day, shift, user_id, room_id, actor):
    with db.transaction() as cur:
        staff = cur.one("SELECT user_id, username FROM users WHERE user_id = %s AND is_active = 1", (user_id,))
        if not staff:
            raise ValidationError("Choose an active account.", "userId")
        if room_id is not None and not cur.one("SELECT room_id FROM rooms WHERE room_id = %s", (room_id,)):
            raise ValidationError("Choose a valid room.", "roomId")
        existing = cur.one(
            """
            SELECT assignment_id FROM staff_assignments
            WHERE assignment_date = %s AND shift_name = %s AND user_id = %s FOR UPDATE
            """,
            (day, shift, user_id),
        )
        if existing:
            cur.execute(
                "UPDATE staff_assignments SET room_id = %s, assigned_by = %s, updated_at = %s WHERE assignment_id = %s",
                (room_id, actor.get("userId"), clock.now(), existing["assignment_id"]),
            )
        else:
            cur.execute(
                """
                INSERT INTO staff_assignments (assignment_date, shift_name, user_id, room_id, assigned_by, updated_at)
                VALUES (%s, %s, %s, %s, %s, %s)
                """,
                (day, shift, user_id, room_id, actor.get("userId"), clock.now()),
            )
        activity.log(cur, actor, "Assignment Saved", "{} assigned to {} on {}.".format(staff["username"], shift, day.isoformat()))


def delete_assignment(assignment_id, actor):
    with db.transaction() as cur:
        row = cur.one(
            """
            SELECT a.assignment_id, a.assignment_date, a.shift_name, u.username FROM staff_assignments a
            JOIN users u ON u.user_id = a.user_id WHERE a.assignment_id = %s
            """,
            (assignment_id,),
        )
        if not row:
            raise QueueError("Assignment not found.", 404)
        cur.execute("DELETE FROM staff_assignments WHERE assignment_id = %s", (assignment_id,))
        activity.log(
            cur, actor, "Assignment Removed",
            "{} removed from {} on {}.".format(row["username"], row["shift_name"], clock.iso(row["assignment_date"])),
        )


# --- Audit queries -------------------------------------------------------------------

def activity_logs(user_id=None, day=None, activity_type=None, shift=None, limit=500):
    """Each log row shows the shift its OWN author was assigned to that day."""
    sql = """
        SELECT l.log_id, l.created_at, l.user_id, l.actor_username, l.actor_full_name,
               l.activity_type, l.description, l.queue_code, l.ip_address,
               a.shift_name, ar.room_name AS assigned_room
        FROM activity_logs l
        LEFT JOIN staff_assignments a
          ON a.user_id = l.user_id AND a.assignment_date = DATE(l.created_at)
        LEFT JOIN rooms ar ON ar.room_id = a.room_id
        WHERE 1 = 1
    """
    params = []
    if user_id is not None:
        sql += " AND l.user_id = %s"
        params.append(user_id)
    if day is not None:
        sql += " AND l.created_at >= %s AND l.created_at < %s"
        params.extend([day, _next_day(day)])
    if activity_type:
        sql += " AND l.activity_type = %s"
        params.append(activity_type)
    if shift:
        sql += " AND a.shift_name = %s"
        params.append(shift)
    sql += " ORDER BY l.created_at DESC, l.log_id DESC LIMIT %s"
    params.append(int(limit))
    logs = []
    for row in db.query(sql, params):
        logs.append(
            {
                "logId": row["log_id"],
                "createdAt": clock.iso(row["created_at"]),
                "actor": row["actor_full_name"],
                "username": row["actor_username"],
                "activityType": row["activity_type"],
                "description": row["description"],
                "queueCode": row["queue_code"] or "",
                "shift": row["shift_name"] or "",
                "assignedRoom": row["assigned_room"] or "",
                "ipAddress": row["ip_address"] or "",
            }
        )
    return logs


def _next_day(day):
    from datetime import timedelta

    return day + timedelta(days=1)


def shift_names():
    return [row["shift_name"] for row in db.query("SELECT DISTINCT shift_name FROM staff_assignments ORDER BY shift_name")]


def auth_events(limit=200):
    rows = db.query(
        """
        SELECT event_id, created_at, username_attempted, event_type, ip_address
        FROM auth_events ORDER BY event_id DESC LIMIT %s
        """,
        (int(limit),),
    )
    return [
        {
            "eventId": row["event_id"],
            "createdAt": clock.iso(row["created_at"]),
            "username": row["username_attempted"],
            "eventType": row["event_type"],
            "ipAddress": row["ip_address"] or "",
        }
        for row in rows
    ]


# --- Rooms and services ------------------------------------------------------------------

def catalog(include_inactive=False):
    where = "" if include_inactive else " WHERE is_active = 1"
    with db.transaction() as cur:
        services = cur.all("SELECT service_id, service_name, is_active FROM services" + where + " ORDER BY service_name")
        rooms = cur.all(
            "SELECT room_id, room_name, default_service_id, display_order, is_active FROM rooms"
            + where + " ORDER BY display_order, room_name"
        )
    return {
        "services": [
            {"serviceId": row["service_id"], "serviceName": row["service_name"], "isActive": bool(row["is_active"])}
            for row in services
        ],
        "rooms": [
            {
                "roomId": row["room_id"],
                "roomName": row["room_name"],
                "defaultServiceId": row["default_service_id"],
                "displayOrder": row["display_order"],
                "isActive": bool(row["is_active"]),
            }
            for row in rooms
        ],
    }


def save_service(service_id, name, is_active, actor):
    with db.transaction() as cur:
        clash = cur.one(
            "SELECT service_id FROM services WHERE LOWER(service_name) = LOWER(%s) AND service_id <> %s",
            (name, service_id or 0),
        )
        if clash:
            raise ValidationError("A service with that name already exists.", "serviceName")
        if service_id:
            cur.execute(
                "UPDATE services SET service_name = %s, is_active = %s WHERE service_id = %s",
                (name, 1 if is_active else 0, service_id),
            )
            if cur.rowcount == 0 and not cur.one("SELECT service_id FROM services WHERE service_id = %s", (service_id,)):
                raise QueueError("Service not found.", 404)
        else:
            cur.execute("INSERT INTO services (service_name, is_active) VALUES (%s, %s)", (name, 1 if is_active else 0))
        activity.log(cur, actor, "Catalog Updated", "Service '{}' saved ({}).".format(name, "active" if is_active else "inactive"))


def save_room(room_id, name, default_service_id, display_order, is_active, actor):
    with db.transaction() as cur:
        clash = cur.one(
            "SELECT room_id FROM rooms WHERE LOWER(room_name) = LOWER(%s) AND room_id <> %s",
            (name, room_id or 0),
        )
        if clash:
            raise ValidationError("A room with that name already exists.", "roomName")
        if default_service_id is not None and not cur.one(
            "SELECT service_id FROM services WHERE service_id = %s", (default_service_id,)
        ):
            raise ValidationError("Choose a valid default service.", "defaultServiceId")
        if room_id:
            if not cur.one("SELECT room_id FROM rooms WHERE room_id = %s FOR UPDATE", (room_id,)):
                raise QueueError("Room not found.", 404)
            if not is_active:
                busy = cur.scalar(
                    "SELECT COUNT(*) AS total FROM visits WHERE room_id = %s AND status IN ('Waiting','On Hold','Called','Serving')",
                    (room_id,),
                )
                if busy:
                    raise QueueError(
                        "This room still has {} patient(s) in its queue. Move or finish them before deactivating it.".format(busy)
                    )
            cur.execute(
                """
                UPDATE rooms SET room_name = %s, default_service_id = %s, display_order = %s, is_active = %s
                WHERE room_id = %s
                """,
                (name, default_service_id, display_order, 1 if is_active else 0, room_id),
            )
        else:
            cur.execute(
                "INSERT INTO rooms (room_name, default_service_id, display_order, is_active) VALUES (%s, %s, %s, %s)",
                (name, default_service_id, display_order, 1 if is_active else 0),
            )
        activity.log(cur, actor, "Catalog Updated", "Room '{}' saved ({}).".format(name, "active" if is_active else "inactive"))
