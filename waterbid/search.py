"""Turn raw source records into ranked, validated opportunity results."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from waterbid import matching
from waterbid.sources import GRANTS, NYC, SAM, Opportunity, ValidationReport, grants, nyc, sam
from waterbid.validation import parse_date

SOURCE_MODULES = {NYC: nyc, SAM: sam, GRANTS: grants}

DEADLINE_FILTERS = (
    "Open or not listed",
    "Open only",
    "Not listed only",
    "Include closed",
)


@dataclass(frozen=True)
class SearchCriteria:
    sources: tuple[str, ...] = (NYC, SAM, GRANTS)
    topic: str = matching.ALL_TOPICS
    keyword: str = ""
    minimum_relevance: str = "Medium or higher"
    deadline_filter: str = DEADLINE_FILTERS[0]

    def validated(self) -> SearchCriteria:
        unknown = set(self.sources) - set(SOURCE_MODULES)
        if unknown or not self.sources:
            raise ValueError("Choose at least one supported data source.")
        if self.topic != matching.ALL_TOPICS and self.topic not in matching.TOPICS:
            raise ValueError(f"Unknown category: {self.topic}")
        if self.minimum_relevance not in matching.MINIMUM_RELEVANCE:
            raise ValueError(f"Unknown relevance level: {self.minimum_relevance}")
        if self.deadline_filter not in DEADLINE_FILTERS:
            raise ValueError(f"Unknown deadline filter: {self.deadline_filter}")
        if len(self.keyword) > 100:
            raise ValueError("Keyword must be 100 characters or fewer.")
        return self


    def to_dict(self) -> dict:
        return {"sources": list(self.sources), "topic": self.topic, "keyword": self.keyword,
                "minimum_relevance": self.minimum_relevance, "deadline_filter": self.deadline_filter}

    @classmethod
    def from_dict(cls, data: dict) -> SearchCriteria:
        """Rebuild saved criteria, rejecting anything a stored record should not contain."""
        if not isinstance(data, dict):
            raise ValueError("Saved search criteria are unreadable.")
        defaults = cls()
        return cls(
            sources=tuple(data.get("sources") or defaults.sources),
            topic=str(data.get("topic") or defaults.topic),
            keyword=str(data.get("keyword") or ""),
            minimum_relevance=str(data.get("minimum_relevance") or defaults.minimum_relevance),
            deadline_filter=str(data.get("deadline_filter") or defaults.deadline_filter),
        ).validated()


@dataclass
class SearchResult:
    records: list[dict] = field(default_factory=list)
    reports: list[ValidationReport] = field(default_factory=list)
    scanned: dict[str, int] = field(default_factory=dict)


def deadline_status(due_date: str, today: date | None = None) -> tuple[str, int | None]:
    """Classify a deadline and return days remaining (negative once passed)."""
    due = parse_date(due_date)
    if due is None:
        return "Not listed", None
    days = (due - (today or date.today())).days
    if days < 0:
        return "Closed", days
    if days == 0:
        return "Due today", 0
    if days <= 7:
        return "Due within 7 days", days
    return "Open", days


def _passes_deadline_filter(status: str, choice: str) -> bool:
    if choice == "Open only":
        return status not in ("Closed", "Not listed")
    if choice == "Not listed only":
        return status == "Not listed"
    if choice == "Open or not listed":
        return status != "Closed"
    return True


@dataclass
class PreparedSource:
    """Normalized, validated, and analyzed notices for one source.

    Preparing is the expensive step (text cleanup and phrase matching), and it
    does not depend on the search filters, so callers cache it per data version.
    """

    source: str
    scanned: int
    report: ValidationReport
    items: list[tuple[Opportunity, matching.Analysis]]


def prepare(source: str, raws: list[dict]) -> PreparedSource:
    if source not in SOURCE_MODULES:
        raise ValueError(f"Unsupported source: {source}")
    module = SOURCE_MODULES[source]
    report = ValidationReport(source)
    items = []
    for raw in raws:
        opportunity = module.normalize(raw, report)
        if opportunity is not None:
            items.append((opportunity, matching.analyze(opportunity.title, opportunity.description)))
    return PreparedSource(source, len(raws), report, items)


def run_search(raw_by_source: dict[str, list[dict]], criteria: SearchCriteria,
               today: date | None = None) -> SearchResult:
    criteria = criteria.validated()
    prepared = [prepare(source, raw_by_source.get(source, [])) for source in criteria.sources]
    return filter_prepared(prepared, criteria, today)


def filter_prepared(prepared: list[PreparedSource], criteria: SearchCriteria,
                    today: date | None = None) -> SearchResult:
    criteria = criteria.validated()
    result = SearchResult()
    best: dict[tuple[str, str], dict] = {}

    for batch in prepared:
        if batch.source not in criteria.sources:
            continue
        source = batch.source
        result.scanned[source] = batch.scanned
        result.reports.append(batch.report)

        for opportunity, analysis in batch.items:
            match = matching.score_analysis(analysis, opportunity.naics,
                                            topic=criteria.topic, keyword=criteria.keyword)
            if match is None or not matching.meets_minimum(match, criteria.minimum_relevance):
                continue
            status, days = deadline_status(opportunity.due_date, today)
            if not _passes_deadline_filter(status, criteria.deadline_filter):
                continue

            record = opportunity.as_record()
            record.update({
                "Deadline status": status,
                "Days left": days,
                "Relevance": match.relevance,
                "Score": match.score,
                "Match reasons": match.reasons,
                "Data issues": "; ".join(opportunity.issues),
            })
            key = (source, opportunity.notice_id or opportunity.title.casefold())
            if key not in best or record["Score"] > best[key]["Score"]:
                best[key] = record

    result.records = sorted(best.values(), key=lambda r: (-r["Score"], r["Source"], r["Title"]))
    return result
