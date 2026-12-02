"""Deadline monitoring: freshness, baselines, change events, and retries."""

from datetime import datetime, timedelta, timezone

import pytest

from tests.conftest import nyc_raw
from waterbid import db, monitor
from waterbid.sources import NYC, nyc

NOW = datetime(2026, 11, 16, 12, 0, tzinfo=timezone.utc)


def watch_nyc(**overrides):
    record = {"Source": "NYC City Record", "Title": "GI design", "Notice ID": "82627P0002",
              "Due date": "2026-11-18", "Official link": "https://example.test"}
    record.update(overrides)
    db.save_to_watchlist(db.LOCAL_USER, record)


def store_nyc(due, fetched_at):
    db.store_notices(NYC, [nyc_raw(due_date=due)], nyc.notice_key)
    with db.connect() as con:
        con.execute("UPDATE notices SET fetched_at = ?", (fetched_at,))


def iso(hours_ago):
    return (NOW - timedelta(hours=hours_ago)).isoformat()


@pytest.mark.parametrize("fetched_at, expected", [
    (iso(-24), monitor.FUTURE),
    (iso(0), monitor.FRESH),
    (iso(48), monitor.FRESH),
    (iso(96), monitor.STALE),
    ("", monitor.MISSING),
    (None, monitor.MISSING),
    ("NOT-A-VALID-DATE", monitor.INVALID),
])
def test_record_age_classification(fetched_at, expected):
    assert monitor.record_age(fetched_at, NOW)[0] == expected


def test_refresh_age_label():
    assert monitor.refresh_age_label(iso(2), NOW) == "Current"
    assert monitor.refresh_age_label(iso(50), NOW) == "Getting old"
    assert monitor.refresh_age_label(iso(100), NOW) == "Outdated"
    assert monitor.refresh_age_label(iso(-5), NOW) == "Check timestamp"
    assert monitor.refresh_age_label(None, NOW) == "Unknown"


def test_first_check_records_baseline(temp_db):
    watch_nyc()
    store_nyc("2026-11-18T16:00:00.000", iso(1))
    stage = monitor.check_deadlines(NOW)
    assert "1 baselined" in stage.summary
    assert db.load_watchlist(db.LOCAL_USER)[0]["Source deadline"] == "2026-11-18T16:00:00.000"
    assert db.event_counts(db.LOCAL_USER)["total"] == 0


def test_change_creates_event_and_advances_baseline_once(temp_db):
    watch_nyc(**{"Source deadline": "2026-11-18T16:00:00.000"})
    store_nyc("2026-11-25T16:00:00.000", iso(1))

    monitor.check_deadlines(NOW)
    saved = db.load_watchlist(db.LOCAL_USER)[0]
    assert saved["Source deadline"] == "2026-11-25T16:00:00.000"
    assert saved["Due date"] == "2026-11-25"
    assert db.event_counts(db.LOCAL_USER) == {"total": 1, "pending": 1}

    # A second run sees the same deadline: no duplicate event, but the check time advances.
    before = db.load_watchlist(db.LOCAL_USER)[0]["Source deadline checked"]
    db.update_watchlist_metadata(db.LOCAL_USER, "NYC City Record", "82627P0002",
                                 {"Source deadline checked": "2000-01-01"})
    stage = monitor.check_deadlines(NOW)
    assert "1 unchanged" in stage.summary
    assert db.event_counts(db.LOCAL_USER)["total"] == 1
    assert db.load_watchlist(db.LOCAL_USER)[0]["Source deadline checked"] >= before

    # A later verified change produces a second event.
    store_nyc("2026-12-02T16:00:00.000", iso(1))
    monitor.check_deadlines(NOW)
    assert db.event_counts(db.LOCAL_USER)["total"] == 2


def test_same_day_time_change_is_detected(temp_db):
    watch_nyc(**{"Source deadline": "2026-11-18T16:00:00.000"})
    store_nyc("2026-11-18T11:00:00.000", iso(1))
    monitor.check_deadlines(NOW)
    assert db.event_counts(db.LOCAL_USER)["total"] == 1


@pytest.mark.parametrize("fetched_at", [iso(96), iso(-24), "", "NOT-A-VALID-DATE"])
def test_untrusted_records_never_change_the_baseline(temp_db, fetched_at):
    watch_nyc(**{"Source deadline": "2026-11-18T16:00:00.000"})
    store_nyc("2026-11-25T16:00:00.000", fetched_at)
    stage = monitor.check_deadlines(NOW)
    assert "1 skipped" in stage.summary
    assert db.load_watchlist(db.LOCAL_USER)[0]["Source deadline"] == "2026-11-18T16:00:00.000"
    assert db.event_counts(db.LOCAL_USER)["total"] == 0


def test_baseline_only_advances_from_expected_value(temp_db):
    watch_nyc(**{"Source deadline": "2026-11-20T16:00:00.000"})
    change = db.record_deadline_change(db.LOCAL_USER, "NYC City Record", "82627P0002", "GI design",
                                       "2026-11-18T16:00:00.000", "2026-11-25T16:00:00.000")
    assert change.event_created and not change.baseline_advanced
    assert db.load_watchlist(db.LOCAL_USER)[0]["Source deadline"] == "2026-11-20T16:00:00.000"


class FlakyNotifier:
    name = "test"

    def __init__(self, fail):
        self.fail = fail
        self.sent = []

    def send(self, event):
        if self.fail:
            raise RuntimeError("delivery offline")
        self.sent.append(event["id"])


def test_failed_notifications_stay_queued_then_retry(temp_db):
    db.record_deadline_change(db.LOCAL_USER, "NYC City Record", "X1", "Contract", "2026-11-18", "2026-11-25")

    stage = monitor.deliver_notifications(FlakyNotifier(fail=True))
    assert not stage.succeeded
    assert db.event_counts(db.LOCAL_USER)["pending"] == 1

    notifier = FlakyNotifier(fail=False)
    stage = monitor.deliver_notifications(notifier)
    assert stage.succeeded and notifier.sent == [1]
    assert db.event_counts(db.LOCAL_USER)["pending"] == 0


def test_run_records_every_stage_even_when_one_fails(temp_db, monkeypatch):
    watch_nyc()

    def offline(pin):
        raise ValueError("offline")

    monkeypatch.setattr(nyc, "fetch_by_pin", offline)
    monkeypatch.setattr(monitor.config, "get_secret", lambda name: None)
    results = monitor.run(notifier=FlakyNotifier(fail=False), now=NOW)
    assert len(results) == 5
    assert not results[0].succeeded
    status = monitor.last_run_status()
    assert status["status"] == "Completed with errors"
    assert len(status["stages"]) == 5


def test_watchlist_requires_notice_id(temp_db):
    with pytest.raises(ValueError):
        db.save_to_watchlist(db.LOCAL_USER, {"Source": "NYC City Record", "Notice ID": "Not listed"})


def test_metadata_updates_are_restricted(temp_db):
    watch_nyc()
    with pytest.raises(ValueError):
        db.update_watchlist_metadata(db.LOCAL_USER, "NYC City Record", "82627P0002", {"Title": "hijack"})


def test_store_skips_records_without_ids(temp_db):
    result = db.store_notices(NYC, [nyc_raw(), {"pin": ""}, "garbage"], nyc.notice_key)
    assert (result.saved, result.skipped) == (1, 2)
    assert db.source_stats()[NYC]["count"] == 1
