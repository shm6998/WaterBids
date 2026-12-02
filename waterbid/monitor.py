"""Watchlist deadline monitoring.

A monitor run refreshes each watchlisted notice from its source, compares the
source deadline with the last verified baseline, records any change as a
persistent event, and then delivers pending events. Events are stored before
delivery, so a failed alert stays queued and is retried on the next run.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone

from waterbid import billing, config, db
from waterbid.http import SourceError
from waterbid.notifications import EmailNotifier, Notifier, default_notifier, email_configured
from waterbid.sources import GRANTS, NYC, SAM, grants, nyc, sam, source_for_label
from waterbid.validation import parse_datetime, to_utc

log = logging.getLogger(__name__)

SOURCE_MODULES = {NYC: nyc, SAM: sam, GRANTS: grants}

# Record freshness classifications.
FRESH, STALE, FUTURE, MISSING, INVALID = "Fresh", "Stale", "Future timestamp", "Missing timestamp", "Invalid timestamp"


@dataclass
class StageResult:
    stage: str
    succeeded: bool = True
    summary: str = ""
    details: list[str] = field(default_factory=list)

    def note(self, message: str) -> None:
        self.details.append(message)
        log.info("[%s] %s", self.stage, message)

    def fail(self, message: str) -> None:
        self.succeeded = False
        self.details.append(message)
        log.warning("[%s] %s", self.stage, message)


# ------------------------------------------------------------- freshness

def record_age(fetched_at: object, now: datetime | None = None) -> tuple[str, float | None]:
    """Classify how recently a source record was collected.

    Only records collected within ``RECORD_FRESHNESS_HOURS`` are trusted to
    verify a deadline. Future timestamps are rejected rather than treated as
    "very fresh".
    """
    if fetched_at is None or not str(fetched_at).strip():
        return MISSING, None
    parsed = parse_datetime(fetched_at)
    if parsed is None:
        return INVALID, None
    try:
        age = ((now or datetime.now(timezone.utc)) - to_utc(parsed)).total_seconds() / 3600
    except (OverflowError, ValueError):
        return INVALID, None
    if age < 0:
        return FUTURE, age
    if age <= config.RECORD_FRESHNESS_HOURS:
        return FRESH, age
    return STALE, age


def refresh_age_label(last_success: object, now: datetime | None = None) -> str:
    """Health label for a source's last successful refresh."""
    status, age = record_age(last_success, now)
    if status == FUTURE:
        return "Check timestamp"
    if age is None:
        return "Unknown"
    if age <= config.REFRESH_CURRENT_HOURS:
        return "Current"
    if age <= config.REFRESH_AGING_HOURS:
        return "Getting old"
    return "Outdated"


# ----------------------------------------------------------- refreshing

CLOSED_OUT = {"Won", "Lost", "Not pursuing"}


def is_active(item: dict) -> bool:
    """Closed-out bids are not refreshed, which saves API requests."""
    return item.get("Pipeline status") not in CLOSED_OUT


def _items_for(watchlist: list[dict], source: str) -> list[dict]:
    """Tracked items from one source, once each even if several users track the same notice."""
    unique: dict[str, dict] = {}
    for item in watchlist:
        if source_for_label(item.get("Source")) == source:
            unique.setdefault(str(item.get("Notice ID") or "").strip(), item)
    return list(unique.values())


def _tracked(user_id: str | None = None) -> list[tuple[str, dict]]:
    """Active tracked items as (user_id, item), optionally for one user."""
    return [(owner, item) for owner, item in db.load_all_watchlists()
            if is_active(item) and (user_id is None or owner == user_id)]


def refresh_nyc(watchlist: list[dict]) -> StageResult:
    stage = StageResult("Refresh NYC City Record")
    items = _items_for(watchlist, NYC)
    refreshed = []
    for item in items:
        pin = str(item.get("Notice ID") or "").strip()
        try:
            matches = [r for r in nyc.fetch_by_pin(pin) if nyc.notice_key(r)]
        except (SourceError, ValueError) as error:
            stage.fail(f"{pin or 'missing PIN'}: {error}")
            continue
        if len(matches) == 1:
            refreshed.append(matches[0])
            stage.note(f"{pin}: verified")
        else:
            stage.fail(f"{pin}: expected one source record, found {len(matches)}")
    if refreshed:
        db.store_notices(NYC, refreshed, nyc.notice_key)
    stage.summary = f"{len(refreshed)} of {len(items)} NYC notices refreshed"
    return stage


def refresh_sam(watchlist: list[dict], api_key: str | None) -> StageResult:
    stage = StageResult("Refresh SAM.gov")
    items = _items_for(watchlist, SAM)
    if items and not api_key:
        stage.fail("SAM_API_KEY is not configured; federal notices were not refreshed.")
        stage.summary = f"0 of {len(items)} federal notices refreshed"
        return stage
    refreshed = 0
    for item in items:
        notice_id = str(item.get("Notice ID") or "").strip()
        try:
            record = sam.fetch_notice(api_key, notice_id, item.get("Published"))
        except (SourceError, ValueError) as error:
            stage.fail(f"{notice_id}: {error}")
            continue
        if record is None:
            stage.fail(f"{notice_id}: not found in the search window")
        elif not sam.deadline_of(record):
            stage.note(f"{notice_id}: source has no response deadline; not used for verification")
        else:
            db.store_notices(SAM, [record], sam.notice_key)
            refreshed += 1
            stage.note(f"{notice_id}: verified")
    stage.summary = f"{refreshed} of {len(items)} federal notices refreshed"
    return stage


def refresh_grants(watchlist: list[dict]) -> StageResult:
    stage = StageResult("Refresh Grants.gov")
    items = _items_for(watchlist, GRANTS)
    stored = {key: raw for key, raw, _ in db.load_notice_rows(GRANTS)} if items else {}
    refreshed = 0
    for item in items:
        opportunity_id = str(item.get("Notice ID") or "").strip()
        number = str((stored.get(opportunity_id) or {}).get("number") or "").strip()
        if not number:
            stage.fail(f"{opportunity_id}: opportunity number unknown; collect Grants.gov notices first")
            continue
        try:
            record = grants.fetch_by_number(number, opportunity_id)
        except (SourceError, ValueError) as error:
            stage.fail(f"{number}: {error}")
            continue
        if record is None:
            stage.fail(f"{number}: no longer listed as forecasted or posted")
            continue
        db.store_notices(GRANTS, [record], grants.notice_key)
        refreshed += 1
        stage.note(f"{number}: verified")
    stage.summary = f"{refreshed} of {len(items)} grants refreshed"
    return stage


# ------------------------------------------------------ change detection

def _index(source: str) -> tuple[dict, dict]:
    """Stored source records by database key and by display notice ID."""
    by_key, by_notice = {}, {}
    for key, raw, fetched_at in db.load_notice_rows(source):
        by_key[key] = (raw, fetched_at)
        if source == NYC:
            pin = str(raw.get("pin") or "").strip()
            if pin:
                by_notice.setdefault(pin, []).append((raw, fetched_at))
    return by_key, by_notice


def _find_source_record(item: dict, source: str, by_key: dict, by_notice: dict) -> tuple[tuple | None, str]:
    notice_id = str(item.get("Notice ID") or "").strip()
    if source == NYC:
        matches = by_notice.get(notice_id, [])
        if len(matches) > 1:
            return None, "several NYC records share this PIN; skipped as ambiguous"
        if matches:
            return matches[0], ""
    found = by_key.get(notice_id)
    return (found, "") if found else (None, "not found in stored source records")


def check_deadlines(now: datetime | None = None, user_id: str | None = None) -> StageResult:
    stage = StageResult("Check deadlines")
    watchlist = _tracked(user_id)
    indexes = {}
    counts = {"changed": 0, "unchanged": 0, "baselined": 0, "skipped": 0}

    for owner, item in watchlist:
        label = f"{item.get('Notice ID') or '?'} ({item.get('Source') or 'unknown source'})"
        source = source_for_label(item.get("Source"))
        if source not in SOURCE_MODULES:
            stage.note(f"{label}: unsupported source; skipped")
            counts["skipped"] += 1
            continue
        if source not in indexes:
            indexes[source] = _index(source)
        found, reason = _find_source_record(item, source, *indexes[source])
        if found is None:
            stage.note(f"{label}: {reason}")
            counts["skipped"] += 1
            continue

        raw, fetched_at = found
        freshness, _ = record_age(fetched_at, now)
        if freshness != FRESH:
            stage.note(f"{label}: source record is {freshness.lower()}; verification skipped")
            counts["skipped"] += 1
            continue

        current = SOURCE_MODULES[source].deadline_of(raw)
        current_dt = parse_datetime(current)
        if current_dt is None:
            stage.note(f"{label}: source deadline unavailable or unreadable")
            counts["skipped"] += 1
            continue

        source_label = item["Source"]
        notice_id = str(item["Notice ID"])
        baseline = item.get("Source deadline")
        if not baseline:
            db.update_watchlist_metadata(owner, source_label, notice_id, {
                "Source deadline": current, "Source deadline checked": db.utc_now()})
            stage.note(f"{label}: baseline recorded ({current})")
            counts["baselined"] += 1
            continue

        baseline_dt = parse_datetime(baseline)
        if baseline_dt is None:
            stage.note(f"{label}: stored baseline {baseline!r} is invalid; skipped")
            counts["skipped"] += 1
            continue
        if baseline_dt == current_dt:
            db.update_watchlist_metadata(owner, source_label, notice_id, {"Source deadline checked": db.utc_now()})
            counts["unchanged"] += 1
            continue

        change = db.record_deadline_change(owner, source_label, notice_id, item.get("Title"), baseline, current)
        counts["changed"] += 1
        stage.note(f"{label}: deadline changed {baseline} -> {current}"
                   + ("" if change.event_created else " (event already logged)")
                   + ("" if change.baseline_advanced else "; baseline was not advanced"))

    stage.summary = (f"{len(watchlist)} tracked: {counts['changed']} changed, {counts['unchanged']} unchanged, "
                     f"{counts['baselined']} baselined, {counts['skipped']} skipped")
    return stage


def deliver_notifications(local_notifier: Notifier | None = None,
                          email_notifier: Notifier | None = None) -> StageResult:
    """Deliver queued deadline changes.

    The single-user install alerts on this computer. Hosted accounts are
    emailed if they have Pro and a verified address; other accounts still see
    the change on their Watchlist page, so their events are closed without email.
    """
    local_notifier = local_notifier or default_notifier()
    email_notifier = email_notifier or EmailNotifier()
    stage = StageResult("Send notifications")
    sent = skipped = 0
    events = db.pending_events()
    for event in events:
        if event["user_id"] == db.LOCAL_USER:
            notifier = local_notifier
        elif event.get("plan") == "pro" and event.get("email") and event.get("email_verified") and email_configured():
            notifier = email_notifier
        else:
            db.mark_event_notified(event["id"])
            skipped += 1
            continue
        try:
            notifier.send(event)
        except Exception as error:  # any delivery failure leaves the event queued
            stage.fail(f"event {event['id']}: delivery failed ({type(error).__name__}); will retry next run")
            continue
        db.mark_event_notified(event["id"])
        sent += 1
    stage.summary = f"{sent} of {len(events)} pending alerts delivered" + (
        f"; {skipped} shown on the website only (no Pro email)" if skipped else "")
    return stage


# ------------------------------------------------------------------ run

def run(notifier: Notifier | None = None, now: datetime | None = None, deliver: bool = True,
        user_id: str | None = None, email_notifier: Notifier | None = None) -> list[StageResult]:
    """Run every stage, continuing past failures, and record the outcome.

    With ``deliver=False`` detected changes stay queued for the scheduled
    monitor to deliver, which is what the web interface uses. ``user_id``
    limits the run to one account's watchlist.
    """
    run_id = uuid.uuid4().hex
    watchlist = [item for _, item in _tracked(user_id)]
    stages = [
        lambda: refresh_nyc(watchlist),
        lambda: refresh_sam(watchlist, config.get_secret("SAM_API_KEY")),
        lambda: refresh_grants(watchlist),
        lambda: check_deadlines(now, user_id),
    ]
    if deliver:
        if billing.configured():
            stages.append(_refresh_subscriptions)
        stages.append(lambda: deliver_notifications(notifier, email_notifier))
    results = []
    for stage_fn in stages:
        try:
            result = stage_fn()
        except Exception as error:  # a crashed stage must not stop the others
            log.exception("Monitor stage crashed")
            result = StageResult("Unexpected error", succeeded=False, summary=f"{type(error).__name__}: {error}")
        db.record_monitor_stage(run_id, result.stage, result.succeeded, result.summary)
        results.append(result)
    return results


def _refresh_subscriptions() -> StageResult:
    stage = StageResult("Check subscriptions")
    stage.summary = f"{billing.refresh_all_plans()} active Pro subscriptions"
    return stage


def last_run_status(now: datetime | None = None) -> dict:
    stages = db.last_monitor_run()
    if not stages:
        return {"status": "No history", "finished_at": None, "age": "Unknown", "stages": []}
    finished = stages[-1]["finished_at"]
    status = "Successful" if all(s["succeeded"] for s in stages) else "Completed with errors"
    _, age = record_age(finished, now)
    if age is None:
        age_label = "Unknown"
    elif age <= 24:
        age_label = "Recent"
    elif age <= 48:
        age_label = "Getting old"
    else:
        age_label = "Outdated"
    return {"status": status, "finished_at": finished, "age": age_label, "stages": stages}
