"""
RQMS v2 setup helper for XAMPP.

  python init_db.py              create .env (with a secret key), the rqms_v2 database,
                                 tables, views and starting data; then optionally set
                                 the Admin password
  python init_db.py --secret     only create/repair FLASK_SECRET_KEY in .env
  python init_db.py --demo       also add sample patients for today (for demos)
  python init_db.py --reset      DROP the database first (asks for confirmation)

Start MySQL in the XAMPP Control Panel before running this.
"""

import argparse
import getpass
import os
import re
import secrets
import shutil
import sys

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ENV_PATH = os.path.join(BASE_DIR, ".env")
SQL_PATH = os.path.join(BASE_DIR, "database", "rqms_v2.sql")


def ensure_env_secret():
    """Create .env from .env.example if needed and make sure it has a strong secret key."""
    if not os.path.exists(ENV_PATH):
        shutil.copyfile(os.path.join(BASE_DIR, ".env.example"), ENV_PATH)
        print("Created .env from .env.example")
    with open(ENV_PATH, encoding="utf-8") as handle:
        text = handle.read()
    from config import secret_key_problem

    match = re.search(r"^FLASK_SECRET_KEY=(.*)$", text, flags=re.MULTILINE)
    current = match.group(1).strip() if match else ""
    if secret_key_problem(current) is None:
        print("FLASK_SECRET_KEY in .env is fine.")
        return
    key = secrets.token_hex(32)
    if match:
        text = text[: match.start()] + "FLASK_SECRET_KEY=" + key + text[match.end():]
    else:
        text += "\nFLASK_SECRET_KEY=" + key + "\n"
    with open(ENV_PATH, "w", encoding="utf-8") as handle:
        handle.write(text)
    print("Wrote a new random FLASK_SECRET_KEY to .env")


def split_sql(script):
    """Split a SQL script on semicolons that are outside quotes and comments."""
    statements, current = [], []
    quote = None
    i = 0
    while i < len(script):
        ch = script[i]
        nxt = script[i + 1] if i + 1 < len(script) else ""
        if quote:
            current.append(ch)
            if ch == "\\" and quote != "`":
                current.append(nxt)
                i += 2
                continue
            if ch == quote:
                quote = None
        elif ch == "-" and nxt == "-":
            end = script.find("\n", i)
            i = len(script) if end == -1 else end
            continue
        elif ch == "/" and nxt == "*":
            end = script.find("*/", i + 2)
            i = len(script) if end == -1 else end + 2
            continue
        elif ch in ("'", '"', "`"):
            quote = ch
            current.append(ch)
        elif ch == ";":
            statement = "".join(current).strip()
            if statement:
                statements.append(statement)
            current = []
        else:
            current.append(ch)
        i += 1
    tail = "".join(current).strip()
    if tail:
        statements.append(tail)
    return statements


def connect(config, database=None):
    import mysql.connector

    return mysql.connector.connect(
        host=config.MYSQL_HOST, port=config.MYSQL_PORT, user=config.MYSQL_USER,
        password=config.MYSQL_PASSWORD, database=database, charset="utf8mb4",
        collation="utf8mb4_unicode_ci",
    )


def apply_schema(config, reset=False):
    name = config.MYSQL_DATABASE
    if not re.fullmatch(r"[A-Za-z0-9_]{1,64}", name):
        sys.exit("MYSQL_DATABASE may contain only letters, digits and underscores.")
    with open(SQL_PATH, encoding="utf-8") as handle:
        script = handle.read().replace("`rqms_v2`", "`{}`".format(name))
    conn = connect(config)
    cursor = conn.cursor()
    if reset:
        answer = input("Type the database name '{}' to DELETE it and all its data: ".format(name))
        if answer.strip() != name:
            sys.exit("Cancelled. Nothing was deleted.")
        cursor.execute("DROP DATABASE IF EXISTS `{}`".format(name))
        print("Dropped database", name)
    version_statements = []
    for statement in split_sql(script):
        if re.search(
            r"INSERT\s+IGNORE\s+INTO\s+schema_version\s+.*VALUES\s*\(3,",
            statement,
            re.IGNORECASE | re.DOTALL,
        ):
            version_statements.append(statement)
        else:
            cursor.execute(statement)
    cursor.execute("SHOW INDEX FROM visits WHERE Key_name = %s", ("uq_visits_day_code",))
    if not cursor.fetchone():
        cursor.execute("ALTER TABLE visits ADD UNIQUE KEY uq_visits_day_code (visit_date, queue_code)")
    cursor.execute("SHOW COLUMNS FROM visits LIKE 'queue_code'")
    queue_code_column = cursor.fetchone()
    if queue_code_column and queue_code_column[1].lower() != "varchar(24)":
        cursor.execute(
            "ALTER TABLE visits MODIFY queue_code VARCHAR(24) NOT NULL "
            "COMMENT 'Printed number, e.g. R-1205-001'"
        )
    for statement in version_statements:
        cursor.execute(statement)
    conn.commit()
    cursor.close()
    conn.close()
    print("Database '{}' is ready (tables, views and starting data).".format(name))


def set_admin_password(config):
    answer = input("Set a new password for the 'admin' account now? [y/N] ").strip().lower()
    if answer != "y":
        print("Admin keeps the starting password Admin@2026 and must change it at first login.")
        return
    from werkzeug.security import generate_password_hash

    from rqms.validation import ValidationError, new_password

    while True:
        first = getpass.getpass("New admin password: ")
        second = getpass.getpass("Repeat password: ")
        if first != second:
            print("The passwords do not match.")
            continue
        try:
            new_password(first, "admin")
        except ValidationError as exc:
            print(exc)
            continue
        break
    conn = connect(config, config.MYSQL_DATABASE)
    cursor = conn.cursor()
    cursor.execute(
        """
        UPDATE users SET password_hash = %s, must_change_password = 0, session_version = session_version + 1,
               password_changed_at = NOW()
        WHERE username = 'admin'
        """,
        (generate_password_hash(first),),
    )
    conn.commit()
    conn.close()
    print("Admin password updated.")


def add_demo_data():
    """Register sample patients through the real queue functions."""
    from rqms import queue, results

    admin = {"userId": 1, "username": "admin", "fullName": "Maria Santos"}
    samples = [
        ("Ana Reyes", 1, 1, "Regular", None, "09171234501", True),
        ("Pedro Gomez", 1, 1, "Priority", "Senior citizen", None, False),
        ("Liza Tan", 3, 4, "Regular", None, "09171234503", True),
        ("Carlos Mendoza", 2, 3, "Regular", None, None, False),
        ("Rosa Lim", 1, 2, "Regular", None, "09171234505", True),
        ("Jose Rizal Santos", 1, 1, "Regular", None, None, False),
        ("Maria Clara Cruz", 2, 3, "Priority", "Pregnant", "09171234507", True),
        ("Andres Bautista", 4, 5, "Regular", None, None, False),
    ]
    created = []
    for name, service_id, room_id, priority, reason, mobile, sms_opt_in in samples:
        visit = queue.register(
            {
                "patientName": name, "hospitalNo": None, "birthDate": None,
                "mobileNo": ("+63" + mobile[1:]) if mobile else None, "smsOptIn": sms_opt_in,
                "serviceId": service_id, "roomId": room_id, "priority": priority, "priorityReason": reason,
            },
            admin,
        )
        created.append(visit)
    first = queue.call_next(1, admin)
    queue.apply_action(first["visitId"], "complete", admin)
    results.mark_ready(first["visitId"], True, admin)
    queue.call_next(3, admin)
    print("Added {} demo patients for today.".format(len(created)))


def main():
    parser = argparse.ArgumentParser(description="Set up the RQMS v2 database on XAMPP.")
    parser.add_argument("--secret", action="store_true", help="only create/repair FLASK_SECRET_KEY in .env")
    parser.add_argument("--reset", action="store_true", help="drop and recreate the database")
    parser.add_argument("--demo", action="store_true", help="add sample patients for today")
    args = parser.parse_args()

    ensure_env_secret()
    if args.secret:
        return

    # Reload settings now that .env exists.
    from dotenv import load_dotenv

    load_dotenv(ENV_PATH, override=True)
    import importlib

    import config as config_module

    importlib.reload(config_module)
    config = config_module.Config

    print("MySQL {}:{} as '{}', database '{}'".format(config.MYSQL_HOST, config.MYSQL_PORT, config.MYSQL_USER, config.MYSQL_DATABASE))
    try:
        apply_schema(config, reset=args.reset)
    except Exception as exc:
        sys.exit(
            "Could not set up the database: {}\nIs MySQL running in the XAMPP Control Panel, "
            "and are MYSQL_USER / MYSQL_PASSWORD in .env correct?".format(exc)
        )
    set_admin_password(config)
    if args.demo:
        add_demo_data()
    print("\nDone. Start RQMS with:  python app.py")


if __name__ == "__main__":
    main()
