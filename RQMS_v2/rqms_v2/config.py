"""Settings for RQMS v2, read from the .env file next to this script."""

import os
from datetime import timedelta

from dotenv import load_dotenv

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(BASE_DIR, ".env"))

# Keys that were ever published in code or docs. The app refuses to start with them.
KNOWN_PUBLIC_SECRET_KEYS = {
    "",
    "rqms-dev-secret-change-in-production",
    "change-this-secret-key-for-capstone",
    "change-me",
}


def _int(name, default):
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default


def _float(name, default):
    try:
        return float(os.getenv(name, str(default)))
    except ValueError:
        return default


def _bool(name, default):
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


class Config:
    # --- Flask / sessions -------------------------------------------------
    SECRET_KEY = os.getenv("FLASK_SECRET_KEY", "")
    SESSION_COOKIE_NAME = "rqms_session"
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = _bool("SESSION_COOKIE_SECURE", False)  # True once served over HTTPS
    PERMANENT_SESSION_LIFETIME = timedelta(hours=_int("SESSION_MAX_HOURS", 12))
    IDLE_TIMEOUT_MINUTES = _int("IDLE_TIMEOUT_MINUTES", 30)
    MAX_CONTENT_LENGTH = 64 * 1024  # API bodies are small JSON objects

    # --- Login protection --------------------------------------------------
    MAX_FAILED_LOGINS = _int("MAX_FAILED_LOGINS", 5)
    LOCKOUT_MINUTES = _int("LOCKOUT_MINUTES", 15)

    # --- Database (XAMPP MySQL / MariaDB) -----------------------------------
    MYSQL_HOST = os.getenv("MYSQL_HOST", "127.0.0.1")
    MYSQL_PORT = _int("MYSQL_PORT", 3306)
    MYSQL_USER = os.getenv("MYSQL_USER", "root")
    MYSQL_PASSWORD = os.getenv("MYSQL_PASSWORD", "")
    MYSQL_DATABASE = os.getenv("MYSQL_DATABASE", "rqms_v2")
    DB_POOL_SIZE = _int("DB_POOL_SIZE", 16)
    REQUIRED_SCHEMA_VERSION = 3

    # --- Hospital text used on tickets, SMS and the display -----------------
    HOSPITAL_NAME = os.getenv("HOSPITAL_NAME", "St. Paul Hospital")
    DEPARTMENT_NAME = os.getenv("DEPARTMENT_NAME", "Radiology Department")
    QUEUE_PREFIX = os.getenv("QUEUE_PREFIX", "R").strip()[:3] or "R"

    # --- Queue algorithm -----------------------------------------------------
    # A Regular patient who has waited this many minutes is ordered like a
    # Priority patient (aging, prevents starvation). 0 turns aging off.
    AGING_MINUTES = _int("AGING_MINUTES", 45)
    # SMS reminder when this many (or fewer) patients are ahead in the room.
    REMINDER_AHEAD = _int("REMINDER_AHEAD", 5)
    # Unfinished visits older than this are closed automatically.
    STALE_VISIT_HOURS = _int("STALE_VISIT_HOURS", 12)

    # --- SMS (SIM800C) -----------------------------------------------------
    SMS_MODE = os.getenv("SMS_MODE", "simulation").strip().lower()  # sim800c | simulation
    SIM800C_PORT = os.getenv("SIM800C_PORT", "COM3")
    SIM800C_BAUDRATE = _int("SIM800C_BAUDRATE", 9600)
    SIM800C_TIMEOUT = _float("SIM800C_TIMEOUT", 5)
    SMS_MAX_ATTEMPTS = _int("SMS_MAX_ATTEMPTS", 3)
    SMS_LOG_RETENTION_DAYS = _int("SMS_LOG_RETENTION_DAYS", 90)
    START_SMS_WORKER = _bool("START_SMS_WORKER", True)

    # --- Server -------------------------------------------------------------
    HOST = os.getenv("RQMS_HOST", "0.0.0.0")
    PORT = _int("RQMS_PORT", 5000)
    THREADS = _int("RQMS_THREADS", 8)

    TESTING = False


def secret_key_problem(key):
    """Return a reason the key is unsafe, or None when it is acceptable."""
    if key in KNOWN_PUBLIC_SECRET_KEYS:
        return "FLASK_SECRET_KEY is missing or uses a published default."
    if len(key) < 32:
        return "FLASK_SECRET_KEY must be at least 32 characters."
    return None
