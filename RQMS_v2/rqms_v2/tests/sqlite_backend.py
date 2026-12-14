"""Test-only database backend: runs the app's SQL on SQLite.

The production SQL is written to work on both: MySQL-only phrases are
translated here (%s -> ?, INSERT IGNORE -> INSERT OR IGNORE, FOR UPDATE removed).
"""

import os
import re
import sqlite3
from datetime import date, datetime

HERE = os.path.dirname(os.path.abspath(__file__))

sqlite3.register_adapter(datetime, lambda value: value.isoformat(" "))
sqlite3.register_adapter(date, lambda value: value.isoformat())
sqlite3.register_converter("DATETIME", lambda raw: datetime.fromisoformat(raw.decode()))
sqlite3.register_converter("DATE", lambda raw: date.fromisoformat(raw.decode()[:10]))


def _dict_row(cursor, row):
    return {column[0]: row[index] for index, column in enumerate(cursor.description)}


def _year(value):
    return int(str(value)[:4]) if value else None


def _month(value):
    return int(str(value)[5:7]) if value else None


class SQLiteBackend:
    name = "sqlite"

    def __init__(self, path):
        self.path = path
        if os.path.exists(path):
            os.remove(path)
        conn = self.connect()
        with open(os.path.join(HERE, "sqlite_schema.sql"), encoding="utf-8") as handle:
            conn.executescript(handle.read())
        conn.commit()
        conn.close()

    def connect(self):
        conn = sqlite3.connect(self.path, detect_types=sqlite3.PARSE_DECLTYPES, timeout=10, check_same_thread=False)
        conn.row_factory = _dict_row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.create_function("YEAR", 1, _year, deterministic=True)
        conn.create_function("MONTH", 1, _month, deterministic=True)
        return conn

    def cursor(self, conn):
        return conn.cursor()

    def prepare(self, sql):
        sql = sql.replace("%s", "?")
        sql = re.sub(r"\bINSERT IGNORE INTO\b", "INSERT OR IGNORE INTO", sql)
        sql = re.sub(r"\s+FOR UPDATE\b", "", sql)
        return sql

    def is_duplicate(self, exc):
        return isinstance(exc, sqlite3.IntegrityError) and "UNIQUE" in str(exc)

    def is_retryable(self, exc):
        return isinstance(exc, sqlite3.OperationalError) and "locked" in str(exc)
