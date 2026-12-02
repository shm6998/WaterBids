"""Delivery channels for deadline-change alerts and opportunity digests."""

from __future__ import annotations

import logging
import smtplib
import ssl
import sys
from email.message import EmailMessage
from typing import Protocol

from waterbid import config
from waterbid.validation import clean_text, parse_datetime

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


class EmailNotifier:
    """Emails the alert to the account holder (``event['email']``)."""

    name = "email"

    def send(self, event: dict) -> None:
        recipient = event.get("email")
        if not recipient:
            raise ValueError("The account has no email address.")
        heading, body = describe(event)
        send_email(recipient, heading, body + "\n\nCheck the official notice and any amendments before relying on "
                                              "the new date.\n\n" + FOOTER)


def default_notifier() -> Notifier:
    if sys.platform == "win32":
        try:
            return WindowsToastNotifier()
        except ImportError:
            log.info("winotify is not installed; deadline alerts will be logged only.")
    return LogNotifier()


# ----------------------------------------------------------------- email

FOOTER = "You are receiving this because you subscribe to WaterBid Pro. Manage alerts on your WaterBid Account page."


def email_configured() -> bool:
    return all(config.get_secret(name) for name in ("SMTP_HOST", "SMTP_USER", "SMTP_PASSWORD"))


def send_email(to: str, subject: str, text: str) -> None:
    """Send a plain-text email through the configured SMTP server (e.g. Gmail with an app password)."""
    if not email_configured():
        raise RuntimeError("Email is not configured (SMTP_HOST, SMTP_USER, SMTP_PASSWORD).")
    host = config.get_secret("SMTP_HOST")
    port = int(config.get_secret("SMTP_PORT") or 587)
    user = config.get_secret("SMTP_USER")
    sender = config.get_secret("EMAIL_FROM") or user

    message = EmailMessage()
    message["From"] = f"WaterBid <{sender}>"
    message["To"] = to
    message["Subject"] = clean_text(subject, 150)
    message.set_content(text)

    context = ssl.create_default_context()
    if port == 465:
        with smtplib.SMTP_SSL(host, port, context=context, timeout=30) as server:
            server.login(user, config.get_secret("SMTP_PASSWORD"))
            server.send_message(message)
    else:
        with smtplib.SMTP(host, port, timeout=30) as server:
            server.starttls(context=context)
            server.login(user, config.get_secret("SMTP_PASSWORD"))
            server.send_message(message)


def _readable(value: object) -> str:
    parsed = parse_datetime(value)
    if parsed is None:
        return str(value or "unknown")
    if parsed.hour == parsed.minute == 0:
        return parsed.strftime("%b %d, %Y")
    return parsed.strftime("%b %d, %Y at %I:%M %p")
