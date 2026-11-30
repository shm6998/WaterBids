"""NYC City Record procurement notices via NYC Open Data (dataset dg92-zbpx)."""

from __future__ import annotations

from waterbid.http import SourceError, get_json
from waterbid.sources import NYC, Opportunity, ValidationReport, accept
from waterbid.validation import clean_text, parse_date

API_URL = "https://data.cityofnewyork.us/resource/dg92-zbpx.json"
DATASET_URL = "https://data.cityofnewyork.us/d/dg92-zbpx"
DETAIL_URL = "https://a856-cityrecord.nyc.gov/RequestDetail/{request_id}"
MAX_LIMIT = 5000

DESCRIPTION_FIELDS = ("additional_description_1", "description", "long_description", "additional_description_2")


def notice_key(raw: dict) -> str | None:
    """Database key. ``request_id`` is unique per City Record entry."""
    key = str(raw.get("request_id") or raw.get("pin") or "").strip()
    return key or None


def is_solicitation(raw: dict) -> bool:
    section = str(raw.get("section_name") or "").lower()
    notice_type = str(raw.get("type_of_notice_description") or "").lower()
    return "procurement" in section and "solicitation" in notice_type


def fetch_recent(limit: int = 1000) -> list[dict]:
    if not 1 <= limit <= MAX_LIMIT:
        raise ValueError(f"NYC limit must be between 1 and {MAX_LIMIT}.")
    payload = get_json(NYC, API_URL, {"$order": "start_date DESC", "$limit": limit, "$where": "start_date IS NOT NULL"})
    return _records(payload)


def fetch_by_pin(pin: str) -> list[dict]:
    pin = str(pin or "").strip()
    if not pin:
        raise ValueError("A PIN is required.")
    payload = get_json(NYC, API_URL, {"pin": pin, "$limit": 20})
    return [record for record in _records(payload) if str(record.get("pin") or "").strip() == pin]


def normalize(raw: dict, report: ValidationReport) -> Opportunity | None:
    report.received += 1
    if not isinstance(raw, dict):
        report.reject("Malformed record")
        return None
    if not is_solicitation(raw):
        report.reject("Not a procurement solicitation")
        return None

    request_id = str(raw.get("request_id") or "").strip()
    parts = []
    for field_name in DESCRIPTION_FIELDS:
        text = clean_text(raw.get(field_name))
        if text and text not in parts:
            parts.append(text)
    description = " ".join(parts)
    deadline = str(raw.get("due_date") or "").strip()
    due = parse_date(deadline)
    published = parse_date(raw.get("start_date"))

    return accept(Opportunity(
        source=NYC,
        notice_id=str(raw.get("pin") or request_id).strip(),
        title=clean_text(raw.get("short_title"), 300),
        agency=clean_text(raw.get("agency_name")),
        published=published.isoformat() if published else "",
        deadline=deadline,
        due_date=due.isoformat() if due else "",
        description=clean_text(description, 4000),
        link=DETAIL_URL.format(request_id=request_id) if request_id.isdigit() else DATASET_URL,
    ), report)


def deadline_of(raw: dict) -> str:
    return str(raw.get("due_date") or "").strip()


def _records(payload: object) -> list[dict]:
    if not isinstance(payload, list):
        raise SourceError(NYC, "unexpected response format.")
    return [record for record in payload if isinstance(record, dict)]
