"""Parsing and validation helpers shared by every data source.

Government feeds are inconsistent: dates arrive in four or five formats,
descriptions contain raw HTML, and identifiers are sometimes blank. Everything
that crosses the boundary into WaterBid goes through these functions so that
the rest of the code can rely on clean values.
"""

from __future__ import annotations

import html
import math
import re
from datetime import date, datetime, timezone

US_STATES = {
    "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "DC", "FL", "GA", "HI", "ID", "IL",
    "IN", "IA", "KS", "KY", "LA", "ME", "MD", "MA", "MI", "MN", "MS", "MO", "MT", "NE",
    "NV", "NH", "NJ", "NM", "NY", "NC", "ND", "OH", "OK", "OR", "PA", "RI", "SC", "SD",
    "TN", "TX", "UT", "VT", "VA", "WA", "WV", "WI", "WY", "PR", "VI", "GU", "AS", "MP",
}

_TAG = re.compile(r"<[^>]+>")
_WHITESPACE = re.compile(r"\s+")
# \x1a is what NYC Open Data emits in place of curly quotes and dashes.
_SUBSTITUTE_BETWEEN_LETTERS = re.compile(r"(?<=\w)\x1a(?=\w)")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f�]")

_NPDES_ID = re.compile(r"^[A-Z]{2}[A-Z0-9]{7}$")
_PWSID = re.compile(r"^[A-Z0-9]{2}\d{7}$")
_NAICS = re.compile(r"^\d{2,6}$")
_SAM_NOTICE_ID = re.compile(r"^[0-9a-fA-F]{32}$|^[0-9a-fA-F-]{36}$")

_DATE_FORMATS = ("%Y-%m-%d", "%m/%d/%Y", "%d-%b-%y", "%d-%b-%Y", "%Y%m%d", "%b %d, %Y")


def clean_text(value: object, max_length: int | None = None) -> str:
    """Return readable plain text: no HTML, entities, or control characters."""
    if value is None:
        return ""
    text = html.unescape(_TAG.sub(" ", str(value)))
    text = _SUBSTITUTE_BETWEEN_LETTERS.sub("'", text).replace("\x1a", "")
    text = _CONTROL.sub(" ", text)
    text = _WHITESPACE.sub(" ", text).strip()
    if max_length is not None and len(text) > max_length:
        text = text[: max_length - 1].rstrip() + "…"
    return text


def parse_datetime(value: object) -> datetime | None:
    """Parse an ISO-8601 timestamp, tolerating a trailing ``Z``."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, datetime):
        return value
    text = str(value).strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        pass
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def parse_date(value: object) -> date | None:
    """Parse any supported date or timestamp format into a ``date``."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip()
    if not text:
        return None
    parsed = parse_datetime(text)
    if parsed is None and len(text) >= 10:
        parsed = parse_datetime(text[:10])
    return parsed.date() if parsed else None


def to_utc(value: datetime) -> datetime:
    """Treat naive timestamps as UTC, which is how WaterBid stores them."""
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def parse_number(value: object, *, field: str = "value", allow_none: bool = False,
                 minimum: float | None = None, exclusive_minimum: bool = False) -> float | None:
    """Convert to a finite float and enforce an optional lower bound.

    Raises ``ValueError`` with a message suitable for showing to a user.
    """
    if value is None or (isinstance(value, str) and not value.strip()) or _is_nan(value):
        if allow_none:
            return None
        raise ValueError(f"{field} is required.")
    if isinstance(value, bool):
        raise ValueError(f"{field} must be a number, not true/false.")
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{field} must be a number (got {value!r}).") from None
    if not math.isfinite(number):
        raise ValueError(f"{field} must be a finite number.")
    if minimum is not None:
        if exclusive_minimum and number <= minimum:
            raise ValueError(f"{field} must be greater than {minimum:g}.")
        if not exclusive_minimum and number < minimum:
            raise ValueError(f"{field} cannot be less than {minimum:g}.")
    return number


def _is_nan(value: object) -> bool:
    return isinstance(value, float) and math.isnan(value)


def normalize_state(value: object) -> str | None:
    code = str(value or "").strip().upper()
    return code if code in US_STATES else None


def normalize_npdes_id(value: object) -> str | None:
    """Return an upper-cased NPDES permit ID (e.g. NY0026191) or None."""
    text = re.sub(r"[\s-]", "", str(value or "")).upper()
    return text if _NPDES_ID.match(text) else None


def normalize_pwsid(value: object) -> str | None:
    """Return a Safe Drinking Water Act system ID (e.g. NY0100189) or None."""
    text = re.sub(r"[\s-]", "", str(value or "")).upper()
    return text if _PWSID.match(text) else None


def normalize_naics(value: object) -> str | None:
    text = str(value or "").strip()
    return text if _NAICS.match(text) else None


def is_sam_notice_id(value: object) -> bool:
    return bool(_SAM_NOTICE_ID.match(str(value or "").strip()))


def as_dict(value: object) -> dict:
    """The value if it is a dict, otherwise an empty dict (for untrusted API payloads)."""
    return value if isinstance(value, dict) else {}


def as_list(value: object) -> list:
    """The value if it is a list, otherwise an empty list (for untrusted API payloads)."""
    return value if isinstance(value, list) else []


def safe_url(value: object) -> str | None:
    """Only pass through http(s) links so a bad feed cannot inject scripts."""
    text = str(value or "").strip()
    return text if text.lower().startswith(("https://", "http://")) else None
