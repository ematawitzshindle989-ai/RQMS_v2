"""Single source of 'now' so every timestamp is consistent and tests can freeze time."""

from datetime import date, datetime

_frozen = None


def now():
    if _frozen is not None:
        return _frozen
    return datetime.now().replace(microsecond=0)


def today():
    return now().date()


def freeze(moment):
    """Tests only: pin the clock to a datetime (None to release)."""
    global _frozen
    _frozen = moment.replace(microsecond=0) if moment else None


def to_datetime(value):
    """Normalise DB values (datetime, date or ISO string) to datetime."""
    if value is None or isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day)
    return datetime.fromisoformat(str(value))


def to_date(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def iso(value):
    """JSON-friendly ISO text for a DB datetime/date value."""
    if value is None:
        return None
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return str(value)
