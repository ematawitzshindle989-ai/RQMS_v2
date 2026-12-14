"""Login, sessions, CSRF protection and access decorators."""

import hmac
import math
import secrets
import time
from datetime import timedelta
from functools import wraps

from flask import abort, current_app, g, jsonify, redirect, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from rqms import activity, clock, db
from rqms.validation import ValidationError, new_password

# Checked when the username does not exist, so a wrong username takes as long
# as a wrong password and response time does not reveal valid usernames.
_DUMMY_HASH = generate_password_hash("rqms-timing-equaliser-not-a-password")

UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def hash_password(password):
    return generate_password_hash(password)


def _user_from_row(row):
    return {
        "userId": row["user_id"],
        "username": row["username"],
        "fullName": row["full_name"],
        "role": row["role"],
        "mustChangePassword": bool(row["must_change_password"]),
        "sessionVersion": row["session_version"],
    }


# --- Login / logout -----------------------------------------------------------

def attempt_login(username, password):
    """Return (user, None) on success or (None, message) on failure."""
    username = (username or "").strip()[:50]
    password = password or ""
    cfg = current_app.config
    now = clock.now()
    with db.transaction() as cur:
        row = cur.one(
            """
            SELECT user_id, username, password_hash, full_name, role, is_active,
                   must_change_password, session_version, failed_login_count, locked_until
            FROM users WHERE LOWER(username) = LOWER(%s) FOR UPDATE
            """,
            (username,),
        )
        if row is None:
            check_password_hash(_DUMMY_HASH, password)
            activity.auth_event(cur, "Login Failed", username)
            return None, "Invalid username or password."

        locked_until = clock.to_datetime(row["locked_until"])
        if locked_until and locked_until > now:
            activity.auth_event(cur, "Login Failed", username, row["user_id"])
            minutes = max(1, math.ceil((locked_until - now).total_seconds() / 60))
            return None, "Too many failed attempts. Try again in {} minute(s).".format(minutes)

        password_ok = check_password_hash(row["password_hash"], password)
        if not password_ok:
            failures = int(row["failed_login_count"]) + 1
            if failures >= cfg["MAX_FAILED_LOGINS"]:
                cur.execute(
                    "UPDATE users SET failed_login_count = 0, locked_until = %s WHERE user_id = %s",
                    (now + timedelta(minutes=cfg["LOCKOUT_MINUTES"]), row["user_id"]),
                )
                activity.auth_event(cur, "Account Locked", username, row["user_id"])
            else:
                cur.execute(
                    "UPDATE users SET failed_login_count = %s WHERE user_id = %s",
                    (failures, row["user_id"]),
                )
            activity.auth_event(cur, "Login Failed", username, row["user_id"])
            return None, "Invalid username or password."

        if not row["is_active"]:
            activity.auth_event(cur, "Login Failed", username, row["user_id"])
            return None, "Invalid username or password."

        cur.execute(
            """
            UPDATE users SET failed_login_count = 0, locked_until = NULL, last_login_at = %s
            WHERE user_id = %s
            """,
            (now, row["user_id"]),
        )
        activity.auth_event(cur, "Login", row["username"], row["user_id"])
        return _user_from_row(row), None


def start_session(user):
    session.clear()
    session.permanent = True
    session["uid"] = user["userId"]
    session["sv"] = user["sessionVersion"]
    session["csrf"] = secrets.token_urlsafe(32)
    session["seen"] = int(time.time())


def end_session(event_type="Logout"):
    user = current_user()
    if user:
        with db.transaction() as cur:
            activity.auth_event(cur, event_type, user["username"], user["userId"])
    session.clear()
    g.user = None


def change_password(user, current_password, password):
    """Change the signed-in user's password; returns the new session version."""
    with db.transaction() as cur:
        row = cur.one(
            "SELECT username, password_hash, session_version FROM users WHERE user_id = %s FOR UPDATE",
            (user["userId"],),
        )
        if not row or not check_password_hash(row["password_hash"], current_password or ""):
            raise ValidationError("Current password is incorrect.", "currentPassword")
        new_password(password, row["username"])
        if check_password_hash(row["password_hash"], password):
            raise ValidationError("Choose a password different from the current one.", "newPassword")
        new_version = int(row["session_version"]) + 1
        cur.execute(
            """
            UPDATE users
            SET password_hash = %s, must_change_password = 0, session_version = %s,
                password_changed_at = %s, failed_login_count = 0, locked_until = NULL
            WHERE user_id = %s
            """,
            (hash_password(password), new_version, clock.now(), user["userId"]),
        )
        activity.auth_event(cur, "Password Changed", row["username"], user["userId"])
    return new_version


# --- Current user ------------------------------------------------------------

def current_user():
    """The signed-in user for this request, or None. Checks idle time and revocation."""
    if "user" in g:
        return g.user
    g.user = None
    uid = session.get("uid")
    if not uid:
        return None

    now_ts = int(time.time())
    idle_limit = current_app.config["IDLE_TIMEOUT_MINUTES"] * 60
    seen = session.get("seen", 0)
    if idle_limit and now_ts - seen > idle_limit:
        try:
            with db.transaction() as cur:
                activity.auth_event(cur, "Session Expired", "user#{}".format(uid), uid)
        finally:
            session.clear()
        g.session_expired = True
        return None

    row = db.query_one(
        """
        SELECT user_id, username, full_name, role, is_active, must_change_password, session_version
        FROM users WHERE user_id = %s
        """,
        (uid,),
    )
    # A password reset or deactivation bumps session_version / is_active and ends old sessions.
    if not row or not row["is_active"] or int(row["session_version"]) != session.get("sv"):
        session.clear()
        return None

    if now_ts - seen > 60:  # refresh the idle timer at most once a minute
        session["seen"] = now_ts
    g.user = _user_from_row(row)
    return g.user


def actor():
    """Audit identity of the current user."""
    user = current_user()
    if not user:
        return activity.SYSTEM_ACTOR
    return {"userId": user["userId"], "username": user["username"], "fullName": user["fullName"]}


# --- CSRF ---------------------------------------------------------------------

def csrf_token():
    token = session.get("csrf")
    if not token:
        token = secrets.token_urlsafe(32)
        session["csrf"] = token
    return token


def verify_csrf():
    """Every state-changing request must echo the session's token in X-CSRF-Token."""
    if request.method not in UNSAFE_METHODS:
        return None
    expected = session.get("csrf")
    sent = request.headers.get("X-CSRF-Token", "")
    if not expected or not hmac.compare_digest(sent, expected):
        return jsonify(
            {
                "success": False,
                "code": "csrf_failed",
                "message": "Your session token expired. Reload the page and try again.",
            }
        ), 400
    return None


# --- Decorators -------------------------------------------------------------------

def _guard(api, admin, allow_password_change):
    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            user = current_user()
            if user is None:
                if api:
                    message = (
                        "Your session expired after inactivity. Please log in again."
                        if g.get("session_expired")
                        else "Please log in."
                    )
                    return jsonify({"success": False, "code": "not_authenticated", "message": message}), 401
                return redirect(url_for("pages.login_page"))
            if user["mustChangePassword"] and not allow_password_change:
                if api:
                    return jsonify(
                        {
                            "success": False,
                            "code": "password_change_required",
                            "message": "Change your password before continuing.",
                        }
                    ), 403
                return redirect(url_for("pages.change_password_page"))
            if admin and user["role"] != "Admin":
                if api:
                    return jsonify({"success": False, "code": "forbidden", "message": "Admin access required."}), 403
                abort(403)
            return view(*args, **kwargs)

        return wrapped

    return decorator


def page_login_required(view=None, allow_password_change=False):
    decorator = _guard(api=False, admin=False, allow_password_change=allow_password_change)
    return decorator(view) if view else decorator


def page_admin_required(view):
    return _guard(api=False, admin=True, allow_password_change=False)(view)


def api_login_required(view=None, allow_password_change=False):
    decorator = _guard(api=True, admin=False, allow_password_change=allow_password_change)
    return decorator(view) if view else decorator


def api_admin_required(view):
    return _guard(api=True, admin=True, allow_password_change=False)(view)
