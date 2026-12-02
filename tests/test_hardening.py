"""Regression tests for bugs found by fuzzing, load testing, and UI review."""

from datetime import date, datetime, timezone
from types import SimpleNamespace

import pytest

from tests.conftest import nyc_raw, sam_raw
from ui.common import md, selected_row, table_key, to_csv
from waterbid import db, dmr, ics, matching, monitor
from waterbid.search import SearchCriteria, filter_prepared, prepare, run_search
from waterbid.sources import GRANTS, NYC, SAM, ValidationReport, echo, grants, usaspending

# ------------------------------------------------------------ hostile payloads

@pytest.mark.parametrize("value", [5, 1.5, True, "10.761", None, {"a": 1}])
def test_grants_tolerates_malformed_list_fields(value):
    raw = {"id": "1", "title": "Water grant", "cfdaList": value, "matchedSearches": value}
    assert grants.normalize(raw, ValidationReport(GRANTS)) is not None


@pytest.mark.parametrize("payload", [
    None, [], {"Results": None}, {"Results": "x"}, {"Results": {"Error": "boom"}},
    {"Results": {"PermFeatures": [None, "x", {"Parameters": "x"},
                                  {"Parameters": [None, {"DischargeMonitoringReports": [None, 5,
                                                   {"NPDESViolations": 7, "LimitValueNmbr": "1"}]}]}]}},
])
def test_echo_effluent_never_crashes_on_malformed_payloads(monkeypatch, payload):
    monkeypatch.setattr(echo, "get_json", lambda *a, **k: payload)
    try:
        echo.effluent_history("NY0026191", date(2025, 1, 1), date(2025, 6, 1))
    except echo.SourceError:
        pass


def test_usaspending_skips_non_dict_recipients(monkeypatch):
    monkeypatch.setattr(usaspending, "post_json",
                        lambda *a, **k: {"results": [None, "x", {"amount": 5, "name": "A"}]})
    query = usaspending.AwardQuery(("221320",), date(2025, 1, 1), date(2025, 6, 1))
    assert [r["Recipient"] for r in usaspending.top_recipients(query)] == ["A"]


# ----------------------------------------------------------------- search

def test_prepared_search_matches_one_shot_search():
    raws = {NYC: [nyc_raw(), nyc_raw(request_id="2", pin="P2", short_title="Office furniture")],
            SAM: [sam_raw()]}
    criteria = SearchCriteria(sources=(NYC, SAM), deadline_filter="Include closed")
    one_shot = run_search(raws, criteria, date(2026, 11, 10))
    prepared = [prepare(source, rows) for source, rows in raws.items()]
    assert filter_prepared(prepared, criteria, date(2026, 11, 10)).records == one_shot.records


def test_prepared_sources_can_be_filtered_by_any_topic():
    prepared = [prepare(NYC, [nyc_raw()])]
    for topic in (matching.ALL_TOPICS, *matching.TOPICS):
        filter_prepared(prepared, SearchCriteria(sources=(NYC,), topic=topic, deadline_filter="Include closed"))


# --------------------------------------------------------------- UI helpers

def test_markdown_escaping_neutralizes_math_links_and_images():
    text = "Budget $5,000 to $10,000 *urgent* [click](http://x) ![img](http://y)"
    escaped = md(text)
    assert "\\$5,000" in escaped and "\\*urgent\\*" in escaped and "\\[click\\]" in escaped
    assert "\\!\\[img\\]" in escaped


def test_csv_export_neutralizes_spreadsheet_formulas():
    data = to_csv([{"Title": "=HYPERLINK(\"http://evil\")", "Amount": -5, "Note": "+1", "Ok": "plain"}]).decode("utf-8-sig")
    assert "'=HYPERLINK" in data and "'+1" in data and "plain" in data
    assert ",-5," in data  # numbers are left alone


def test_table_key_changes_with_contents():
    assert table_key("t", [1, 2]) != table_key("t", [1, 2, 3])
    assert table_key("t", [1, 2]) == table_key("t", [1, 2])


def test_selected_row_ignores_out_of_range_selection():
    event = SimpleNamespace(selection=SimpleNamespace(rows=[5]))
    assert selected_row(event, [{"a": 1}]) is None
    assert selected_row(SimpleNamespace(selection=SimpleNamespace(rows=[0])), [{"a": 1}]) == {"a": 1}
    assert selected_row(None, [{"a": 1}]) is None


# ------------------------------------------------------- watchlist tracking

def watch(**extra):
    db.save_to_watchlist(db.LOCAL_USER, {"Source": "NYC City Record", "Notice ID": "P1", "Title": "Design", **extra})


def test_bid_status_and_notes_are_saved_and_validated(temp_db):
    watch()
    assert db.update_watchlist_tracking(db.LOCAL_USER, "NYC City Record", "P1", "Preparing bid", "  Pre-bid on 12/3  ")
    saved = db.load_watchlist(db.LOCAL_USER)[0]
    assert saved["Pipeline status"] == "Preparing bid" and saved["Notes"] == "Pre-bid on 12/3"
    with pytest.raises(ValueError):
        db.update_watchlist_tracking(db.LOCAL_USER, "NYC City Record", "P1", "Daydreaming", "")
    with pytest.raises(ValueError):
        db.update_watchlist_tracking(db.LOCAL_USER, "NYC City Record", "P1", "Won", "x" * (db.MAX_NOTES_LENGTH + 1))
    assert not db.update_watchlist_tracking(db.LOCAL_USER, "NYC City Record", "missing", "Won", "")


def test_monitor_skips_closed_out_bids(temp_db, monkeypatch):
    watch(**{"Pipeline status": "Lost"})
    calls = []
    monkeypatch.setattr(monitor.nyc, "fetch_by_pin", lambda pin: calls.append(pin) or [])
    monkeypatch.setattr(monitor.config, "get_secret", lambda name: None)
    monitor.run(deliver=False)
    assert calls == []
    assert "0 tracked" in monitor.check_deadlines().summary


def test_monitor_still_checks_items_without_a_status(temp_db):
    watch()
    assert "1 tracked" in monitor.check_deadlines().summary


# -------------------------------------------------------------- calendar

def test_calendar_export_is_valid_ics():
    items = [
        {"Source": "NYC City Record", "Notice ID": "P1", "Title": "Design; phase 1, \"GI\"",
         "Source deadline": "2026-11-18T16:00:00.000", "Due date": "2026-11-18", "Official link": "https://x.test/1"},
        {"Source": "Grants.gov", "Notice ID": "9", "Title": "Grant", "Due date": "2026-12-31"},
        {"Source": "SAM.gov federal", "Notice ID": "x", "Title": "No date", "Due date": "Not listed"},
        {"Source": "SAM.gov federal", "Notice ID": "y", "Title": "Zoned " + "é" * 80,
         "Source deadline": "2026-12-15T14:00:00-05:00"},
    ]
    text = ics.watchlist_calendar(items, now=datetime(2026, 11, 1, tzinfo=timezone.utc))
    assert text.startswith("BEGIN:VCALENDAR\r\n") and text.endswith("END:VCALENDAR\r\n")
    assert text.count("BEGIN:VEVENT") == 3
    assert "DTSTART:20261118T160000\r\n" in text
    assert "DTSTART;VALUE=DATE:20261231" in text
    assert "DTSTART:20261215T190000Z" in text
    assert "Design\\; phase 1\\, " in text
    assert all(len(line.encode()) <= 75 for line in text.split("\r\n"))


# ---------------------------------------------------------- DMR CSV import

def test_lab_csv_import_maps_headers_and_nondetects():
    data = ("DATE,Concentration,Flow,Hours,MDL,PQL\n"
            "2026-11-03,12.5,1.8,24,0.5,2\n"
            "11/10/2026,<2,1.6,24,,2\n"
            "2026-11-17,ND,1.7,24,0.5,2\n"
            ",,,,,\n").encode("utf-8-sig")
    rows = dmr.samples_from_csv(data)
    assert len(rows) == 3
    assert rows[0] == {"Sample Date": date(2026, 11, 3), "Result": 12.5, "Flow": 1.8, "Duration (hours)": 24.0,
                       "Qualifier": "Detected", "DL": 0.5, "RL": 2.0}
    assert rows[1]["Qualifier"] == "Below detection limit" and rows[1]["Result"] == 2.0
    assert rows[2]["Qualifier"] == "Not detected (ND)" and rows[2]["Result"] is None


def test_lab_csv_template_round_trips_and_flags_nondetects():
    rows = dmr.samples_from_csv(dmr.CSV_TEMPLATE.encode())
    with pytest.raises(ValueError, match="permit-specific handling"):
        dmr.validate_samples(rows, date(2026, 11, 1), date(2026, 11, 30))
    detected = [r for r in rows if r["Qualifier"] == "Detected"]
    assert len(dmr.validate_samples(detected, date(2026, 11, 1), date(2026, 11, 30))) == 1


@pytest.mark.parametrize("data, message", [
    (b"Flow,Hours\n1,2\n", "Sample Date and Result"),
    (b"Date,Result\n", "no sample rows"),
    (b"x" * (dmr.MAX_CSV_BYTES + 1), "larger than 1 MB"),
])
def test_lab_csv_import_rejects_bad_files(data, message):
    with pytest.raises(ValueError, match=message):
        dmr.samples_from_csv(data)


# ------------------------------------------------------------ hosted mode

@pytest.mark.parametrize("flag, url, expected", [
    ("1", "http://localhost:8501/", True),
    ("0", "https://waterbid.streamlit.app/", False),
    ("", "https://waterbid.streamlit.app/watchlist", True),
    ("", "http://localhost:8501/", False),
    ("", "http://127.0.0.1:8501/", False),
])
def test_hosted_mode_detection(monkeypatch, flag, url, expected):
    import ui.common as common

    monkeypatch.setattr(common.config, "get_secret", lambda name: flag)
    monkeypatch.setattr(common.st, "context", SimpleNamespace(url=url))
    assert common.is_hosted() is expected


def test_secrets_tolerate_wrapping_quotes(monkeypatch):
    from waterbid import config

    monkeypatch.setenv("WATERBID_TEST_SECRET", '  "abc123"  ')
    assert config.get_secret("WATERBID_TEST_SECRET") == "abc123"
    monkeypatch.setenv("WATERBID_TEST_SECRET", "'x'")
    assert config.get_secret("WATERBID_TEST_SECRET") == "x"


def test_sam_explains_rejected_keys(monkeypatch):
    from waterbid.http import SourceError
    from waterbid.sources import sam

    def rejected(*args, **kwargs):
        raise SourceError(SAM, "the requested record was not found (HTTP 404).", 404)

    monkeypatch.setattr(sam, "get_json", rejected)
    assert "did not accept the API key" in sam.fetch_recent("bad", 100, 2).interruption
    with pytest.raises(SourceError, match="did not accept the API key"):
        sam.fetch_notice("bad", "abc")


def test_database_outages_are_recognized():
    import sqlite3

    import psycopg
    from psycopg_pool import PoolTimeout

    assert db.is_unavailable(PoolTimeout("timed out"))
    assert db.is_unavailable(psycopg.OperationalError("password authentication failed"))
    assert db.is_unavailable(sqlite3.OperationalError("database is locked"))
    assert not db.is_unavailable(ValueError("bad input"))
