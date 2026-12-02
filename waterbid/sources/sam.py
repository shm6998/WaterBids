"""SAM.gov Contract Opportunities API (requires a free SAM.gov API key)."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

from waterbid.http import SourceError, get_json
from waterbid.sources import SAM, Opportunity, ValidationReport, accept
from waterbid.validation import clean_text, is_sam_notice_id, normalize_naics, parse_date, safe_url

API_URL = "https://api.sam.gov/opportunities/v2/search"
SEARCH_URL = "https://sam.gov/search/?index=opp"
PAGE_SIZE = 100
MAX_RECORDS = 5000
MAX_LOOKBACK_DAYS = 365  # the API rejects posted-date ranges longer than a year


@dataclass
class FetchResult:
    records: list[dict] = field(default_factory=list)
    pages: list[dict] = field(default_factory=list)
    reported_total: int | None = None
    interruption: str | None = None


def notice_key(raw: dict) -> str | None:
    key = str(raw.get("noticeId") or "").strip()
    return key or None


def fetch_recent(api_key: str, count: int = 500, days: int = 30, today: date | None = None) -> FetchResult:
    """Page through recently posted notices.

    Stops at the first failed page and reports why, keeping what was already
    retrieved, so a rate limit midway through still yields usable results.
    """
    if not api_key:
        raise ValueError("A SAM.gov API key is required.")
    if not 1 <= count <= MAX_RECORDS:
        raise ValueError(f"SAM.gov record count must be between 1 and {MAX_RECORDS}.")
    if not 1 <= days <= MAX_LOOKBACK_DAYS:
        raise ValueError(f"SAM.gov lookback must be between 1 and {MAX_LOOKBACK_DAYS} days.")

    today = today or datetime.now(timezone.utc).date()
    window = {"postedFrom": _fmt(today - timedelta(days=days)), "postedTo": _fmt(today)}
    result = FetchResult()

    # SAM.gov's ``offset`` is a page index, not a record offset.
    for page in range(math.ceil(count / PAGE_SIZE)):
        try:
            payload = get_json(SAM, API_URL, {"api_key": api_key, "limit": PAGE_SIZE, "offset": page, **window})
            batch = payload.get("opportunitiesData") if isinstance(payload, dict) else None
            if not isinstance(batch, list):
                raise SourceError(SAM, "unexpected response format.")
        except SourceError as error:
            result.interruption = f"Stopped at page {page + 1}: {_explain(error)}"
            result.pages.append({"Page": page + 1, "Returned": 0, "Status": "Stopped"})
            break

        if result.reported_total is None and isinstance(payload.get("totalRecords"), int):
            result.reported_total = payload["totalRecords"]
        result.pages.append({"Page": page + 1, "Returned": len(batch), "Status": "OK"})
        result.records.extend(item for item in batch if isinstance(item, dict))
        if len(batch) < PAGE_SIZE:
            break

    result.records = result.records[:count]
    return result


def fetch_notice(api_key: str, notice_id: str, posted: str | None = None,
                 today: date | None = None) -> dict | None:
    """Fetch a single notice by ID, searching around its posting date."""
    if not api_key:
        raise ValueError("A SAM.gov API key is required.")
    today = today or datetime.now(timezone.utc).date()
    posted_date = parse_date(posted)
    if posted_date:
        start, end = posted_date - timedelta(days=7), min(posted_date + timedelta(days=7), today)
    else:
        start, end = today - timedelta(days=180), today
    if start > end:
        start = end - timedelta(days=7)

    try:
        payload = get_json(SAM, API_URL, {
            "api_key": api_key, "noticeid": notice_id, "limit": 10,
            "postedFrom": _fmt(start), "postedTo": _fmt(end),
        })
    except SourceError as error:
        raise _explain(error) from None
    batch = payload.get("opportunitiesData") if isinstance(payload, dict) else None
    if not isinstance(batch, list):
        raise SourceError(SAM, "unexpected response format.")
    matches = [item for item in batch if isinstance(item, dict) and item.get("noticeId") == notice_id]
    if len(matches) > 1:
        raise SourceError(SAM, f"{len(matches)} records share notice ID {notice_id}.")
    return matches[0] if matches else None


def normalize(raw: dict, report: ValidationReport) -> Opportunity | None:
    report.received += 1
    if not isinstance(raw, dict):
        report.reject("Malformed record")
        return None

    notice_id = str(raw.get("noticeId") or "").strip()
    description = str(raw.get("description") or "").strip()
    # The search endpoint usually returns a URL to the description, not the text.
    if description.lower().startswith(("http://", "https://")):
        description = ""
    deadline = str(raw.get("responseDeadLine") or "").strip()
    due = parse_date(deadline)
    published = parse_date(raw.get("postedDate"))
    link = safe_url(raw.get("uiLink"))
    if not link:
        link = f"https://sam.gov/opp/{notice_id}/view" if is_sam_notice_id(notice_id) else SEARCH_URL

    return accept(Opportunity(
        source=SAM,
        notice_id=notice_id,
        title=clean_text(raw.get("title"), 300),
        agency=clean_text(raw.get("fullParentPathName") or raw.get("organizationName")),
        published=published.isoformat() if published else "",
        deadline=deadline,
        due_date=due.isoformat() if due else "",
        description=clean_text(description, 4000) or "See the official SAM.gov notice for the full description.",
        link=link,
        naics=normalize_naics(raw.get("naicsCode")) or "",
    ), report)


def deadline_of(raw: dict) -> str:
    return str(raw.get("responseDeadLine") or "").strip()


def _explain(error: SourceError) -> SourceError:
    """SAM.gov answers an unrecognized API key with 404 rather than 401; say so."""
    if error.status in (401, 403, 404):
        return SourceError(SAM, "SAM.gov did not accept the API key. Check that SAM_API_KEY is the exact key "
                                "from your SAM.gov account, without quotes.", error.status)
    return error


def _fmt(value: date) -> str:
    return value.strftime("%m/%d/%Y")
