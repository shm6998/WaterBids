"""Helpers shared by the Streamlit pages."""

from __future__ import annotations

import csv
import io
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import streamlit as st

from waterbid import config
from waterbid.http import SourceError
from waterbid.validation import parse_datetime, to_utc

PRELIMINARY = ("Preliminary decision support only. Results are not a regulatory determination, "
               "and the official notice, permit, or regulation always governs.")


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
    if not rows:
        return b""
    buffer = io.StringIO()
    fields = list(dict.fromkeys(key for row in rows for key in row))
    writer = csv.DictWriter(buffer, fieldnames=fields, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue().encode("utf-8-sig")


def show_error(error: Exception) -> None:
    """Report a lookup failure without exposing internals."""
    if isinstance(error, ValueError):
        st.warning(str(error))
    elif isinstance(error, SourceError):
        st.error(f"{error} Try again in a few minutes.")
    else:
        st.error("Something went wrong while loading this data. Please try again.")


def sam_api_key() -> str | None:
    return config.get_secret("SAM_API_KEY")


def selected_row(event) -> int | None:
    """Index of the row selected in an ``st.dataframe`` with ``on_select``."""
    rows = getattr(getattr(event, "selection", None), "rows", None) or []
    return rows[0] if rows else None
