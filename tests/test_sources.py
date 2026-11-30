"""Source parsing and request validation, using recorded response shapes (no network)."""

from datetime import date

import pytest
import requests

from waterbid import http
from waterbid.http import SourceError
from waterbid.sources import echo, sam, sdwis, usaspending

EFFLUENT_RESPONSE = {"Results": {"PermFeatures": [{
    "PermFeatureNmbr": "001",
    "Parameters": [{
        "ParameterDesc": "BOD, 5-day, 20 deg. C",
        "MonitoringLocationDesc": "Effluent Gross",
        "DischargeMonitoringReports": [
            {"MonitoringPeriodEndDate": "31-JAN-25", "StatisticalBaseDesc": "MO AVG", "LimitValueTypeDesc": "Concentration2",
             "LimitValueNmbr": "30", "LimitUnitDesc": "mg/L", "DMRValueNmbr": "12", "DMRUnitDesc": "mg/L",
             "ExceedencePct": None, "NPDESViolations": []},
            {"MonitoringPeriodEndDate": "28-FEB-25", "StatisticalBaseDesc": "MO AVG", "LimitValueTypeDesc": "Concentration2",
             "LimitValueNmbr": "25", "LimitUnitDesc": "mg/L", "DMRValueNmbr": "31", "DMRUnitDesc": "mg/L",
             "ExceedencePct": "24", "NPDESViolations": [{"ViolationCode": "E90"}]},
            {"MonitoringPeriodEndDate": "28-FEB-25", "StatisticalBaseDesc": "DAILY MX", "LimitValueTypeDesc": "Concentration3",
             "LimitValueNmbr": None, "LimitUnitDesc": "mg/L", "DMRValueNmbr": None, "NODIDesc": "No Discharge"},
        ],
    }],
}]}}


def test_effluent_history_flattens_and_parses(monkeypatch):
    monkeypatch.setattr(echo, "get_json", lambda *a, **k: EFFLUENT_RESPONSE)
    rows = echo.effluent_history("NY0026191", date(2025, 1, 1), date(2025, 6, 30))
    assert len(rows) == 3
    exceedance = next(r for r in rows if r["Exceedance %"])
    assert exceedance["Period end"] == "2025-02-28"
    assert exceedance["Reported"] == 31.0 and exceedance["Violations"] == "E90"


def test_current_limits_keep_latest_numeric_limit(monkeypatch):
    monkeypatch.setattr(echo, "get_json", lambda *a, **k: EFFLUENT_RESPONSE)
    limits = echo.current_limits(echo.effluent_history("NY0026191", date(2025, 1, 1), date(2025, 6, 30)))
    assert limits == [{"Outfall": "001", "Parameter": "BOD, 5-day, 20 deg. C", "Location": "Effluent Gross",
                       "Statistic": "MO AVG", "Limit": 25.0, "Unit": "mg/L", "Limit type": "Concentration2",
                       "As of": "2025-02-28"}]


@pytest.mark.parametrize("kwargs, message", [
    ({"permit_id": "bad"}, "NPDES"),
    ({"state": "ZZ", "name": "x"}, "state"),
    ({"state": "NY"}, "name or city"),
])
def test_echo_search_validates_input(kwargs, message):
    with pytest.raises(ValueError, match=message):
        echo.search_facilities(**kwargs)


def test_echo_history_window_is_bounded():
    with pytest.raises(ValueError, match="three years"):
        echo.effluent_history("NY0026191", date(2020, 1, 1), date(2025, 1, 1))


def test_sdwis_system_rows_and_validation(monkeypatch):
    payload = [{"pwsid": "NY0100189", "pws_name": "ALBANY CITY", "city_name": "ALBANY", "state_code": "NY",
                "pws_type_code": "CWS", "primary_source_code": "SW", "owner_type_code": "L",
                "population_served_count": 98000, "service_connections_count": 29000},
               {"pwsid": "garbage"}]
    captured = {}

    def fake_get(source, url, *a, **k):
        captured["url"] = url
        return payload

    monkeypatch.setattr(sdwis, "get_json", fake_get)
    rows = sdwis.search_systems("ny", name="albany", min_population=1000)
    assert [r["PWSID"] for r in rows] == ["NY0100189"]
    assert rows[0]["Type"] == "Community water system"
    assert "PWS_NAME/CONTAINING/ALBANY" in captured["url"]
    assert "POPULATION_SERVED_COUNT/>/999" in captured["url"]
    with pytest.raises(ValueError):
        sdwis.search_systems("NY", name="a")
    with pytest.raises(ValueError):
        sdwis.violations("NOPE")


def test_usaspending_query_validation():
    good = usaspending.AwardQuery(("221320",), date(2025, 1, 1), date(2025, 12, 31), state="ny")
    assert good.validated().state == "NY"
    for bad in (
        usaspending.AwardQuery(("abc",), date(2025, 1, 1), date(2025, 12, 31)),
        usaspending.AwardQuery(("221320",), date(2006, 1, 1), date(2025, 12, 31)),
        usaspending.AwardQuery(("221320",), date(2025, 12, 31), date(2025, 1, 1)),
        usaspending.AwardQuery(("221320",), date(2025, 1, 1), date(2025, 12, 31), state="ZZ"),
    ):
        with pytest.raises(ValueError):
            bad.validated()


def test_usaspending_rows_drop_records_without_amounts(monkeypatch):
    payload = {"results": [
        {"Recipient Name": "ACME WATER", "Award Amount": 1000.5, "NAICS": {"code": "221320", "description": "SEWAGE"},
         "generated_internal_id": "CONT_AWD_1", "Start Date": "2025-01-01"},
        {"Recipient Name": "NO AMOUNT", "Award Amount": None},
    ], "page_metadata": {"hasNext": False}}
    monkeypatch.setattr(usaspending, "post_json", lambda *a, **k: payload)
    rows, more = usaspending.search_awards(
        usaspending.AwardQuery(("221320",), date(2025, 1, 1), date(2025, 12, 31)))
    assert len(rows) == 1 and not more
    assert rows[0]["Link"] == "https://www.usaspending.gov/award/CONT_AWD_1"


def test_sam_fetch_stops_on_rate_limit_but_keeps_earlier_pages(monkeypatch):
    calls = []

    def fake_get(source, url, params):
        calls.append(params["offset"])
        if params["offset"] == 1:
            raise SourceError(source, "rate limit reached (HTTP 429).", 429)
        return {"totalRecords": 250, "opportunitiesData": [{"noticeId": str(i)} for i in range(100)]}

    monkeypatch.setattr(sam, "get_json", fake_get)
    result = sam.fetch_recent("key", count=300, days=30)
    assert len(result.records) == 100
    assert "429" in result.interruption
    assert calls == [0, 1]  # offset is a page index, not a record offset
    with pytest.raises(ValueError):
        sam.fetch_recent("key", count=100, days=400)


def test_sam_fetch_trims_to_requested_count(monkeypatch):
    pages = iter([[{"noticeId": f"a{i}"} for i in range(100)], [{"noticeId": f"b{i}"} for i in range(100)]])
    monkeypatch.setattr(sam, "get_json", lambda *a, **k: {"opportunitiesData": next(pages)})
    result = sam.fetch_recent("key", count=150, days=7)
    assert len(result.records) == 150 and result.interruption is None


class FakeResponse:
    def __init__(self, status, headers=None, body=None):
        self.status_code = status
        self.headers = headers or {}
        self.ok = 200 <= status < 300
        self._body = body

    def json(self):
        if self._body is None:
            raise ValueError("no json")
        return self._body


def test_http_errors_never_include_request_parameters(monkeypatch):
    monkeypatch.setattr(http.session(), "request", lambda *a, **k: FakeResponse(403))
    with pytest.raises(SourceError) as error:
        http.get_json("SAM.gov federal", "https://api.example.test", {"api_key": "SECRET-KEY"})
    assert "SECRET-KEY" not in str(error.value)
    assert "403" in str(error.value)


def test_http_retries_transient_errors_once(monkeypatch):
    responses = iter([FakeResponse(503, {"Retry-After": "0"}), FakeResponse(200, body={"ok": True})])
    monkeypatch.setattr(http.session(), "request", lambda *a, **k: next(responses))
    assert http.get_json("Test", "https://api.example.test") == {"ok": True}


def test_http_does_not_retry_long_rate_limits(monkeypatch):
    calls = []

    def fake(*a, **k):
        calls.append(1)
        return FakeResponse(429, {"Retry-After": "3600"})

    monkeypatch.setattr(http.session(), "request", fake)
    with pytest.raises(SourceError, match="429"):
        http.get_json("Test", "https://api.example.test")
    assert len(calls) == 1


def test_http_wraps_connection_errors(monkeypatch):
    def boom(*a, **k):
        raise requests.ConnectionError("dns failure for https://x?api_key=SECRET")

    monkeypatch.setattr(http.session(), "request", boom)
    monkeypatch.setattr(http.time, "sleep", lambda s: None)
    with pytest.raises(SourceError) as error:
        http.get_json("Test", "https://api.example.test")
    assert "SECRET" not in str(error.value)
