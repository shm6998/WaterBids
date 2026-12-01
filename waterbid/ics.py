"""iCalendar (.ics) export of watchlist deadlines, for Outlook, Google, and Apple calendars."""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone

from waterbid import __version__
from waterbid.validation import clean_text, parse_date, parse_datetime, to_utc

REMINDER_DAYS = 3


def watchlist_calendar(items: list[dict], now: datetime | None = None) -> str:
    """One event per tracked deadline, with a reminder three days before.

    Deadlines that include a time become timed events; date-only deadlines
    become all-day events. Items without a valid deadline are skipped.
    """
    stamp = (now or datetime.now(timezone.utc)).strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", f"PRODID:-//WaterBid//{__version__}//EN",
             "CALSCALE:GREGORIAN", "METHOD:PUBLISH", "X-WR-CALNAME:WaterBid deadlines"]

    for item in items:
        raw = item.get("Source deadline") or item.get("Due date")
        moment = parse_datetime(raw)
        day = parse_date(raw)
        if day is None:
            continue
        uid_seed = f"{item.get('Source')}|{item.get('Notice ID')}"
        title = clean_text(item.get("Title"), 200) or "Untitled opportunity"
        description = " · ".join(part for part in (
            clean_text(item.get("Agency")), f"Notice {clean_text(item.get('Notice ID'))}",
            clean_text(item.get("Source")), clean_text(item.get("Official link")),
        ) if part)

        lines += ["BEGIN:VEVENT",
                  f"UID:{hashlib.sha1(uid_seed.encode()).hexdigest()}@waterbid",
                  f"DTSTAMP:{stamp}"]
        if moment is not None and (moment.hour or moment.minute) and isinstance(raw, str) and "T" in raw:
            start = moment if moment.tzinfo is None else to_utc(moment)
            suffix = "Z" if moment.tzinfo is not None else ""
            lines += [f"DTSTART:{start:%Y%m%dT%H%M%S}{suffix}",
                      f"DTEND:{start + timedelta(minutes=30):%Y%m%dT%H%M%S}{suffix}"]
        else:
            lines += [f"DTSTART;VALUE=DATE:{day:%Y%m%d}",
                      f"DTEND;VALUE=DATE:{day + timedelta(days=1):%Y%m%d}"]
        lines += [f"SUMMARY:{_escape('Due: ' + title)}", f"DESCRIPTION:{_escape(description)}"]
        link = clean_text(item.get("Official link"))
        if link.startswith(("https://", "http://")):
            lines.append(f"URL:{link}")
        lines += ["BEGIN:VALARM", "ACTION:DISPLAY", f"DESCRIPTION:{_escape('Bid due soon: ' + title)}",
                  f"TRIGGER:-P{REMINDER_DAYS}D", "END:VALARM", "END:VEVENT"]

    lines.append("END:VCALENDAR")
    return "\r\n".join(_fold(line) for line in lines) + "\r\n"


def _escape(text: str) -> str:
    return (text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
            .replace("\r", "").replace("\n", "\\n"))


def _fold(line: str) -> str:
    """Wrap lines at 75 octets as RFC 5545 requires."""
    encoded = line.encode("utf-8")
    if len(encoded) <= 75:
        return line
    parts, current = [], b""
    for char in line:
        piece = char.encode("utf-8")
        if len(current) + len(piece) > (75 if not parts else 74):
            parts.append(current.decode("utf-8"))
            current = b""
        current += piece
    parts.append(current.decode("utf-8"))
    return "\r\n ".join(parts)
