import os

import pytest

from waterbid import config, db

TABLES = ("digest_sent", "saved_searches", "monitor_runs", "deadline_events", "watchlist", "users",
          "refreshes", "notices")


@pytest.fixture(params=["sqlite", "postgres"])
def temp_db(request, tmp_path, monkeypatch):
    """An empty database for one test: a SQLite file, and Postgres when TEST_DATABASE_URL is set."""
    if request.param == "postgres":
        url = os.environ.get("TEST_DATABASE_URL")
        if not url:
            pytest.skip("Set TEST_DATABASE_URL to run database tests on Postgres.")
        import psycopg

        with psycopg.connect(url, autocommit=True) as con:
            for table in TABLES:
                con.execute(f"DROP TABLE IF EXISTS {table}")
        db._initialized.discard(url)
        monkeypatch.setattr(config, "database_url", lambda: url)
        return url
    monkeypatch.setattr(config, "database_url", lambda: None)
    path = tmp_path / "waterbid_test.sqlite3"
    monkeypatch.setattr(config, "DB_PATH", path)
    return path


def nyc_raw(**overrides):
    record = {
        "request_id": "20261014029",
        "pin": "82627P0002",
        "section_name": "Procurement",
        "type_of_notice_description": "Solicitation",
        "short_title": "Green infrastructure design services",
        "agency_name": "Environmental Protection",
        "start_date": "2026-10-21T00:00:00.000",
        "due_date": "2026-11-18T16:00:00.000",
        "additional_description_1": "<p>Design of stormwater bioretention for water quality.</p>",
    }
    record.update(overrides)
    return record


def sam_raw(**overrides):
    record = {
        "noticeId": "0123456789abcdef0123456789abcdef",
        "title": "Wastewater treatment plant upgrade",
        "fullParentPathName": "DEPT OF DEFENSE.ARMY",
        "postedDate": "2026-11-01",
        "responseDeadLine": "2026-12-15T14:00:00-05:00",
        "naicsCode": "221320",
        "description": "https://api.sam.gov/prod/opportunities/v1/noticedesc?noticeid=x",
    }
    record.update(overrides)
    return record
