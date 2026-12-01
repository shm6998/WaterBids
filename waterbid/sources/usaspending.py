"""Historical federal contract awards from USAspending.gov (no key required)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from waterbid.http import SourceError, post_json
from waterbid.validation import (
    as_dict,
    clean_text,
    normalize_naics,
    normalize_state,
    parse_date,
    parse_number,
)

SOURCE = "USAspending.gov"
AWARDS_URL = "https://api.usaspending.gov/api/v2/search/spending_by_award/"
RECIPIENTS_URL = "https://api.usaspending.gov/api/v2/search/spending_by_category/recipient/"
AWARD_PAGE = "https://www.usaspending.gov/award/{id}"
EARLIEST_DATE = date(2007, 10, 1)  # API search floor
CONTRACT_TYPES = ["A", "B", "C", "D"]  # definitive contracts, BPA calls, purchase and delivery orders
MAX_LIMIT = 100

AWARD_FIELDS = [
    "Award ID", "Recipient Name", "Award Amount", "Awarding Agency", "Awarding Sub Agency",
    "Start Date", "End Date", "Description", "NAICS", "Place of Performance State Code",
    "generated_internal_id",
]


@dataclass(frozen=True)
class AwardQuery:
    naics_codes: tuple[str, ...]
    start: date
    end: date
    state: str | None = None
    keyword: str = ""

    def validated(self) -> AwardQuery:
        codes = tuple(code for code in (normalize_naics(c) for c in self.naics_codes) if code)
        if not codes:
            raise ValueError("Select at least one valid NAICS code (2 to 6 digits).")
        if self.start < EARLIEST_DATE:
            raise ValueError(f"USAspending search starts on {EARLIEST_DATE:%B %d, %Y}.")
        if self.start > self.end:
            raise ValueError("The start date must be on or before the end date.")
        if self.end > date.today():
            raise ValueError("The end date cannot be in the future.")
        state = None
        if self.state:
            state = normalize_state(self.state)
            if state is None:
                raise ValueError(f"{self.state!r} is not a valid two-letter state code.")
        keyword = self.keyword.strip()
        if keyword and len(keyword) < 3:
            raise ValueError("Keywords must be at least three characters.")
        return AwardQuery(codes, self.start, self.end, state, keyword)

    def filters(self) -> dict:
        filters = {
            "award_type_codes": CONTRACT_TYPES,
            "naics_codes": list(self.naics_codes),
            "time_period": [{"start_date": self.start.isoformat(), "end_date": self.end.isoformat()}],
        }
        if self.state:
            filters["place_of_performance_locations"] = [{"country": "USA", "state": self.state}]
        if self.keyword:
            filters["keywords"] = [self.keyword]
        return filters


def search_awards(query: AwardQuery, limit: int = 50, page: int = 1) -> tuple[list[dict], bool]:
    """Largest matching awards first. Returns ``(rows, has_more)``."""
    query = query.validated()
    if not 1 <= limit <= MAX_LIMIT:
        raise ValueError(f"Limit must be between 1 and {MAX_LIMIT}.")
    payload = post_json(SOURCE, AWARDS_URL, {
        "filters": query.filters(), "fields": AWARD_FIELDS,
        "limit": limit, "page": page, "sort": "Award Amount", "order": "desc",
    }, timeout=90)
    results = payload.get("results") if isinstance(payload, dict) else None
    if not isinstance(results, list):
        raise SourceError(SOURCE, "unexpected response format.")
    has_more = bool(as_dict(payload.get("page_metadata")).get("hasNext"))
    return [row for row in (_award_row(r) for r in results) if row], has_more


def top_recipients(query: AwardQuery, limit: int = 10) -> list[dict]:
    """Recipients ranked by obligated amount across all matching awards."""
    query = query.validated()
    payload = post_json(SOURCE, RECIPIENTS_URL, {
        "filters": query.filters(), "category": "recipient", "limit": limit, "page": 1,
    }, timeout=90)
    results = payload.get("results") if isinstance(payload, dict) else None
    if not isinstance(results, list):
        raise SourceError(SOURCE, "unexpected response format.")
    rows = []
    for item in filter(None, map(as_dict, results)):
        try:
            amount = parse_number(item.get("amount"), field="amount")
        except ValueError:
            continue
        rows.append({"Recipient": clean_text(item.get("name")) or "Unknown recipient",
                     "UEI": clean_text(item.get("uei")), "Obligated amount": amount})
    return rows


def _award_row(raw: dict) -> dict | None:
    if not isinstance(raw, dict):
        return None
    try:
        amount = parse_number(raw.get("Award Amount"), field="Award amount")
    except ValueError:
        return None
    naics = raw.get("NAICS") if isinstance(raw.get("NAICS"), dict) else {}
    internal_id = str(raw.get("generated_internal_id") or "").strip()
    start, end = parse_date(raw.get("Start Date")), parse_date(raw.get("End Date"))
    return {
        "Recipient": clean_text(raw.get("Recipient Name")) or "Unknown recipient",
        "Amount": amount,
        "Agency": clean_text(raw.get("Awarding Agency")),
        "Sub-agency": clean_text(raw.get("Awarding Sub Agency")),
        "NAICS": f"{naics.get('code', '')} {clean_text(naics.get('description')).title()}".strip(),
        "State": clean_text(raw.get("Place of Performance State Code")),
        "Start": start.isoformat() if start else "",
        "End": end.isoformat() if end else "",
        "Description": clean_text(raw.get("Description"), 500).capitalize(),
        "Award ID": clean_text(raw.get("Award ID")),
        "Link": AWARD_PAGE.format(id=internal_id) if internal_id else "",
    }
