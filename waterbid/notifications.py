"""Delivery channels for deadline-change alerts."""

from __future__ import annotations

import logging
import sys
from typing import Protocol

from waterbid.validation import parse_datetime

log = logging.getLogger(__name__)


class Notifier(Protocol):
    name: str

    def send(self, event: dict) -> None:
        """Deliver one deadline-change event. Raise on failure."""


def describe(event: dict) -> tuple[str, str]:
    title = event.get("title") or "Untitled opportunity"
    body = (f"{title}\nPrevious: {_readable(event.get('previous_deadline'))}\n"
            f"Updated: {_readable(event.get('current_deadline'))}")
    return "WaterBid: bid deadline changed", body


class LogNotifier:
    """Writes alerts to the log. Used on servers and in tests."""

    name = "log"

    def send(self, event: dict) -> None:
        heading, body = describe(event)
        log.warning("%s | %s", heading, body.replace("\n", " | "))


class WindowsToastNotifier:
    """Native Windows notification via the optional ``winotify`` package."""

    name = "windows-toast"

    def __init__(self) -> None:
        from winotify import Notification  # noqa: F401  (fail fast if unavailable)

    def send(self, event: dict) -> None:
        from winotify import Notification

        heading, body = describe(event)
        Notification(app_id="WaterBid", title=heading, msg=body, duration="long").show()


def default_notifier() -> Notifier:
    if sys.platform == "win32":
        try:
            return WindowsToastNotifier()
        except ImportError:
            log.info("winotify is not installed; deadline alerts will be logged only.")
    return LogNotifier()


def _readable(value: object) -> str:
    parsed = parse_datetime(value)
    if parsed is None:
        return str(value or "unknown")
    if parsed.hour == parsed.minute == 0:
        return parsed.strftime("%b %d, %Y")
    return parsed.strftime("%b %d, %Y at %I:%M %p")
