"""Grants.gov funding opportunities (public search2 API, no key required)."""

from __future__ import annotations

from waterbid.http import SourceError, post_json
from waterbid.sources import GRANTS, Opportunity, ValidationReport, accept
from waterbid.validation import as_dict, as_list, clean_text, parse_date

SEARCH_URL = "https://api.grants.gov/v1/api/search2"
DETAIL_URL = "https://www.grants.gov/search-results-detail/{id}"
MAX_ROWS = 1000

# Searches run by the collector; results are merged and de-duplicated by ID.
DEFAULT_KEYWORDS = (
    "wastewater", "drinking water", "stormwater", "water quality",
    "water infrastructure", "environmental remediation", "brownfields", "PFAS",
)
STATUSES = "forecasted|posted"


def notice_key(raw: dict) -> str | None:
    key = str(raw.get("id") or "").strip()
    return key if key.isdigit() else None


def search(keyword: str = "", rows: int = 250, opportunity_number: str = "") -> list[dict]:
    if not 1 <= rows <= MAX_ROWS:
        raise ValueError(f"Grants.gov rows must be between 1 and {MAX_ROWS}.")
    body = {"rows": rows, "oppStatuses": STATUSES}
    if keyword.strip():
        body["keyword"] = keyword.strip()
    if opportunity_number.strip():
        body["oppNum"] = opportunity_number.strip()
    payload = post_json(GRANTS, SEARCH_URL, body)
    if not isinstance(payload, dict) or payload.get("errorcode") not in (0, None):
        raise SourceError(GRANTS, clean_text(as_dict(payload).get("msg")) or "the search failed.")
    hits = as_dict(payload.get("data")).get("oppHits")
    if not isinstance(hits, list):
        raise SourceError(GRANTS, "unexpected response format.")
    return [hit for hit in hits if isinstance(hit, dict)]


def search_many(keywords=DEFAULT_KEYWORDS, rows: int = 250) -> list[dict]:
    """Run several keyword searches and merge them by opportunity ID.

    Search hits carry no description, so each record remembers which searches
    returned it. Grants.gov matched those terms against the full synopsis,
    which makes them the best available relevance signal.
    """
    merged: dict[str, dict] = {}
    for keyword in keywords:
        for hit in search(keyword, rows):
            key = notice_key(hit)
            if not key:
                continue
            record = merged.setdefault(key, {**hit, "matchedSearches": []})
            record["matchedSearches"].append(keyword)
    return list(merged.values())


def fetch_by_number(opportunity_number: str, opportunity_id: str) -> dict | None:
    matches = [hit for hit in search(rows=25, opportunity_number=opportunity_number)
               if notice_key(hit) == opportunity_id]
    return matches[0] if matches else None


def normalize(raw: dict, report: ValidationReport) -> Opportunity | None:
    report.received += 1
    if not isinstance(raw, dict):
        report.reject("Malformed record")
        return None
    opportunity_id = notice_key(raw)
    if opportunity_id is None:
        report.reject("Missing opportunity ID")
        return None

    deadline = str(raw.get("closeDate") or "").strip()
    due = parse_date(deadline)
    published = parse_date(raw.get("openDate"))
    number = clean_text(raw.get("number"))
    assistance = ", ".join(clean_text(code) for code in as_list(raw.get("cfdaList")) if code)
    status = clean_text(raw.get("oppStatus")).capitalize()
    searches = ", ".join(clean_text(term) for term in as_list(raw.get("matchedSearches")) if term)
    summary = " · ".join(part for part in (
        f"Synopsis matches: {searches}" if searches else "",
        f"Opportunity number {number}" if number else "",
        f"Assistance listing {assistance}" if assistance else "",
        f"Status: {status}" if status else "",
    ) if part)

    return accept(Opportunity(
        source=GRANTS,
        notice_id=opportunity_id,
        title=clean_text(raw.get("title"), 300),
        agency=clean_text(raw.get("agency") or raw.get("agencyCode")),
        published=published.isoformat() if published else "",
        deadline=deadline,
        due_date=due.isoformat() if due else "",
        description=summary,
        link=DETAIL_URL.format(id=opportunity_id),
        kind="Grant",
    ), report)


def deadline_of(raw: dict) -> str:
    return str(raw.get("closeDate") or "").strip()
