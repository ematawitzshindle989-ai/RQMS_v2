"""Input checks shared by the API. Each helper returns a clean value or raises ValidationError."""

import re
from datetime import date


class ValidationError(ValueError):
    """Bad input from the user; the message is safe to show."""

    def __init__(self, message, field=None):
        super().__init__(message)
        self.field = field


_SPACES = re.compile(r"\s+")


def text(value, field, label, max_len, required=True, min_len=1):
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise ValidationError(label + " must be text.", field)
    value = _SPACES.sub(" ", value).strip()
    if not value:
        if required:
            raise ValidationError(label + " is required.", field)
        return None
    if len(value) < min_len:
        raise ValidationError("{} must be at least {} characters.".format(label, min_len), field)
    if len(value) > max_len:
        raise ValidationError("{} must be {} characters or fewer.".format(label, max_len), field)
    return value


def person_name(value, field="patientName", label="Patient name"):
    name = text(value, field, label, 100, min_len=2)
    if not re.fullmatch(r"[A-Za-zÀ-ÿÑñ .,'\-]+", name):
        raise ValidationError(label + " may contain letters, spaces, periods, commas, apostrophes and hyphens only.", field)
    return name


def integer(value, field, label, minimum=1, required=True):
    if value in (None, ""):
        if required:
            raise ValidationError(label + " is required.", field)
        return None
    if isinstance(value, bool):
        raise ValidationError(label + " must be a number.", field)
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise ValidationError(label + " must be a number.", field) from None
    if number < minimum:
        raise ValidationError(label + " is not valid.", field)
    return number


def boolean(value, field, label):
    if isinstance(value, bool):
        return value
    raise ValidationError(label + " must be true or false.", field)


def iso_date(value, field, label, required=True):
    if value in (None, ""):
        if required:
            raise ValidationError(label + " is required.", field)
        return None
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValidationError(label + " must be a date (YYYY-MM-DD).", field)
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ValidationError(label + " is not a real date.", field) from None


def choice(value, field, label, options):
    if value not in options:
        raise ValidationError("Choose a valid " + label.lower() + ".", field)
    return value


# --- Philippine mobile numbers --------------------------------------------

def ph_mobile(value, field="mobileNo"):
    """Accept 09171234567, 9171234567, 639171234567 or +639171234567 -> +639171234567."""
    if not isinstance(value, str):
        raise ValidationError("Enter a mobile number.", field)
    digits = re.sub(r"[\s\-().]", "", value)
    if digits.startswith("+63"):
        rest = digits[3:]
    elif digits.startswith("63") and len(digits) == 12:
        rest = digits[2:]
    elif digits.startswith("09") and len(digits) == 11:
        rest = digits[1:]
    elif digits.startswith("9") and len(digits) == 10:
        rest = digits
    else:
        rest = ""
    if not re.fullmatch(r"9\d{9}", rest):
        raise ValidationError("Enter a Philippine mobile number, for example 0917 123 4567.", field)
    return "+63" + rest


def format_mobile(e164):
    """+639171234567 -> 0917 123 4567"""
    if not e164 or not e164.startswith("+63") or len(e164) != 13:
        return e164 or ""
    local = "0" + e164[3:]
    return "{} {} {}".format(local[:4], local[4:7], local[7:])


def mask_mobile(e164):
    """+639171234567 -> 0917 *** 4567 (shown on lists)"""
    if not e164 or len(e164) != 13:
        return ""
    local = "0" + e164[3:]
    return "{} *** {}".format(local[:4], local[7:])


# --- Passwords ---------------------------------------------------------------

def new_password(value, username=None, field="newPassword"):
    if not isinstance(value, str) or not (8 <= len(value) <= 128):
        raise ValidationError("Password must be 8 to 128 characters.", field)
    if not re.search(r"[A-Za-z]", value) or not re.search(r"\d", value):
        raise ValidationError("Password must contain at least one letter and one number.", field)
    if username and username.lower() in value.lower():
        raise ValidationError("Password must not contain the username.", field)
    return value


def username(value, field="username"):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{3,50}", value.strip()):
        raise ValidationError(
            "Username must be 3-50 characters: letters, numbers, dots, underscores or hyphens.", field
        )
    return value.strip()
