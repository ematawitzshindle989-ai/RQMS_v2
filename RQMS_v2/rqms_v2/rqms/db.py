"""Database access: a MySQL connection pool and small transaction helpers.

Every write happens inside `with transaction() as cur:`. The block commits when
it finishes and rolls back if anything raises, so a half-done change can never
be saved.
"""

import time
from contextlib import contextmanager
from functools import wraps

from config import Config


class DatabaseNotReady(RuntimeError):
    """The database is missing, unreachable or on an older schema."""


class MySQLBackend:
    """Production backend: mysql-connector-python with a connection pool."""

    name = "mysql"

    def __init__(self, config=Config):
        from mysql.connector import errorcode, pooling
        from mysql.connector.constants import ClientFlag

        self._errorcode = errorcode
        self._pool = pooling.MySQLConnectionPool(
            # rowcount = rows MATCHED by an UPDATE (not only rows changed), so
            # "UPDATE ... WHERE status = 'Waiting'" checks are reliable.
            client_flags=[ClientFlag.FOUND_ROWS],
            pool_name="rqms_pool",
            pool_size=max(2, min(32, config.DB_POOL_SIZE)),
            pool_reset_session=True,
            host=config.MYSQL_HOST,
            port=config.MYSQL_PORT,
            user=config.MYSQL_USER,
            password=config.MYSQL_PASSWORD,
            database=config.MYSQL_DATABASE,
            charset="utf8mb4",
            collation="utf8mb4_unicode_ci",
            autocommit=False,
            connection_timeout=5,
        )

    def connect(self):
        return self._pool.get_connection()

    def cursor(self, conn):
        # buffered: results are read at once, so a second query never hits "Unread result found"
        return conn.cursor(dictionary=True, buffered=True)

    def prepare(self, sql):
        return sql

    def is_duplicate(self, exc):
        return getattr(exc, "errno", None) == self._errorcode.ER_DUP_ENTRY

    def is_retryable(self, exc):
        return getattr(exc, "errno", None) in (
            self._errorcode.ER_LOCK_DEADLOCK,       # 1213
            self._errorcode.ER_LOCK_WAIT_TIMEOUT,   # 1205
        )


_backend = None


def set_backend(backend):
    """Install a backend (the app factory does this; tests install SQLite)."""
    global _backend
    _backend = backend


def get_backend():
    global _backend
    if _backend is None:
        try:
            _backend = MySQLBackend()
        except Exception as exc:  # mysql.connector raises several error types
            raise DatabaseNotReady(
                "Cannot connect to MySQL at {}:{} (database '{}'). Start MySQL in the "
                "XAMPP Control Panel and check MYSQL_* in .env. Details: {}".format(
                    Config.MYSQL_HOST, Config.MYSQL_PORT, Config.MYSQL_DATABASE, exc
                )
            ) from exc
    return _backend


class Cursor:
    """Thin wrapper so the same SQL text works on every backend."""

    def __init__(self, backend, conn):
        self._backend = backend
        self._conn = conn
        self._cur = backend.cursor(conn)

    def execute(self, sql, params=()):
        self._cur.execute(self._backend.prepare(sql), tuple(params))
        return self

    def fetchone(self):
        return self._cur.fetchone()

    def fetchall(self):
        return self._cur.fetchall()

    def one(self, sql, params=()):
        return self.execute(sql, params).fetchone()

    def all(self, sql, params=()):
        return self.execute(sql, params).fetchall()

    def scalar(self, sql, params=()):
        row = self.one(sql, params)
        if not row:
            return None
        return next(iter(row.values()))

    @property
    def rowcount(self):
        return self._cur.rowcount

    @property
    def lastrowid(self):
        return self._cur.lastrowid

    def close(self):
        try:
            self._cur.close()
        except Exception:
            pass


@contextmanager
def transaction():
    backend = get_backend()
    conn = backend.connect()
    cur = Cursor(backend, conn)
    try:
        yield cur
        conn.commit()
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    finally:
        cur.close()
        conn.close()


def query(sql, params=()):
    with transaction() as cur:
        return cur.all(sql, params)


def query_one(sql, params=()):
    with transaction() as cur:
        return cur.one(sql, params)


def retry_on_deadlock(func):
    """Re-run a whole service function (it rolled back) if MySQL picked it as a deadlock victim."""

    @wraps(func)
    def wrapped(*args, **kwargs):
        for attempt in range(3):
            try:
                return func(*args, **kwargs)
            except Exception as exc:
                backend = _backend
                retryable = backend is not None and getattr(backend, "is_retryable", lambda e: False)(exc)
                if attempt == 2 or not retryable:
                    raise
                time.sleep(0.05 * (attempt + 1))
        return None

    return wrapped


def is_duplicate_error(exc):
    try:
        return get_backend().is_duplicate(exc)
    except DatabaseNotReady:
        return False


def check_schema(required_version=Config.REQUIRED_SCHEMA_VERSION):
    """Return (ok, message). Used at start-up and by /api/health."""
    try:
        row = query_one("SELECT MAX(version) AS version FROM schema_version")
    except DatabaseNotReady as exc:
        return False, str(exc)
    except Exception as exc:
        return False, (
            "Database '{}' is not initialised. Import database/rqms_v2.sql in phpMyAdmin "
            "or run: python init_db.py  (details: {})".format(Config.MYSQL_DATABASE, exc)
        )
    version = row["version"] if row else None
    if version is None or int(version) < required_version:
        return False, "Database schema version {} found; version {} is required.".format(
            version, required_version
        )
    return True, "Database ready (schema version {}).".format(version)
