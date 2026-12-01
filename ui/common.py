"""Helpers shared by the Streamlit pages."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from datetime import datetime, timezone
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import streamlit as st

from waterbid import config
from waterbid.http import SourceError
from waterbid.validation import parse_datetime, to_utc

PRELIMINARY = ("Preliminary decision support only. Results are not a regulatory determination, "
               "and the official notice, permit, or regulation always governs.")

_MARKDOWN_SPECIAL = re.compile(r"([\\`*_{}\[\]()#+\-.!|$~<>])")
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def md(text: object) -> str:
    """Escape text from outside sources so Streamlit shows it literally.

    Without this, "$5,000 to $10,000" renders as LaTeX and feed text could
    inject links or images.
    """
    return _MARKDOWN_SPECIAL.sub(r"\\\1", str(text if text is not None else ""))


LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


def is_hosted() -> bool:
    """True on the public website, where developer and scheduling details are hidden.

    Set ``WATERBID_PUBLIC`` to 1 or 0 (environment or secrets) to override the
    automatic check, which treats any non-local address as public.
    """
    flag = (config.get_secret("WATERBID_PUBLIC") or "").strip().lower()
    if flag in ("1", "true", "yes"):
        return True
    if flag in ("0", "false", "no"):
        return False
    try:
        host = (urlparse(st.context.url).hostname or "").lower()
    except Exception:
        return False
    return bool(host) and host not in LOCAL_HOSTS and not host.endswith(".localhost")


def page_header(title: str, subtitle: str) -> None:
    st.title(title)
    st.caption(subtitle)


def format_timestamp(value: object, empty: str = "Never") -> str:
    parsed = parse_datetime(value)
    if parsed is None:
        return empty
    local = to_utc(parsed).astimezone(ZoneInfo(config.DISPLAY_TIMEZONE))
    return local.strftime("%b %d, %Y %I:%M %p %Z")


def hours_since(value: object) -> float | None:
    parsed = parse_datetime(value)
    if parsed is None:
        return None
    return (datetime.now(timezone.utc) - to_utc(parsed)).total_seconds() / 3600


def to_csv(rows: list[dict]) -> bytes:
    """CSV with spreadsheet-formula injection neutralized (OWASP CSV injection)."""
    if not rows:
        return b""
    buffer = io.StringIO()
    fields = list(dict.fromkeys(key for row in rows for key in row))
    writer = csv.DictWriter(buffer, fieldnames=fields, extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow({key: _safe_cell(value) for key, value in row.items()})
    return buffer.getvalue().encode("utf-8-sig")


def _safe_cell(value: object) -> object:
    if isinstance(value, str) and value.startswith(_FORMULA_PREFIXES):
        return "'" + value
    return value


def show_error(error: Exception) -> None:
    """Report a lookup failure without exposing internals."""
    if isinstance(error, ValueError):
        st.warning(str(error))
    elif isinstance(error, SourceError):
        message = str(error)
        st.error(message if "try again" in message.lower() or "retry" in message.lower()
                 else f"{message} Try again in a few minutes.")
    else:
        st.error("Something went wrong while loading this data. Please try again.")


def sam_api_key() -> str | None:
    return config.get_secret("SAM_API_KEY")


def table_key(prefix: str, *parts: object) -> str:
    """A widget key that changes whenever the table's contents change.

    Streamlit remembers a selected row by position, so reusing a key after the
    rows change would select a different record (or one that no longer exists).
    """
    digest = hashlib.sha1(json.dumps(parts, default=str, sort_keys=True).encode()).hexdigest()[:12]
    return f"{prefix}_{digest}"


def selected_row(event, rows: list) -> dict | None:
    """The row selected in an ``st.dataframe`` with ``on_select``, if still valid."""
    indexes = getattr(getattr(event, "selection", None), "rows", None) or []
    if indexes and 0 <= indexes[0] < len(rows):
        return rows[indexes[0]]
    return None


def remember(key: str, default):
    """Keep a widget's value when the user visits another page and comes back.

    Streamlit discards widget state for pages that are not on screen, so the
    value is mirrored into a plain session key. Pass ``on_change=store`` and
    ``args=(key,)`` to the widget.
    """
    shadow = f"_kept_{key}"
    if key not in st.session_state:
        st.session_state[key] = st.session_state.get(shadow, default)
    return st.session_state[key]


def store(key: str) -> None:
    st.session_state[f"_kept_{key}"] = st.session_state[key]


def flash(kind: str, message: str) -> None:
    """Queue a message to show after the next rerun."""
    st.session_state.setdefault("_flash", []).append((kind, message))


def show_flashes() -> None:
    for kind, message in st.session_state.pop("_flash", []):
        getattr(st, kind)(message)
