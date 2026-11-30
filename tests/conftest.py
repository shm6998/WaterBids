import pytest

from waterbid import config


@pytest.fixture
def temp_db(tmp_path, monkeypatch):
    """Point every database call at an empty, per-test SQLite file."""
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
