"""Government data sources.

Procurement sources (NYC, SAM.gov, Grants.gov) produce *opportunities*, which
share one normalized record shape so that search, the watchlist, and the
deadline monitor can treat them uniformly. Reference sources (ECHO, SDWIS,
USAspending) are looked up on demand and are not stored.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from waterbid.validation import parse_date

# Keys used in the ``notices`` table. They predate the display labels and are
# kept unchanged so existing databases remain valid.
NYC = "NYC Open Data"
SAM = "SAM.gov federal"
GRANTS = "Grants.gov"

LABELS = {NYC: "NYC City Record", SAM: "SAM.gov federal", GRANTS: "Grants.gov"}
SOURCE_FOR_LABEL = {label: source for source, label in LABELS.items()}
# Older watchlist entries stored the database key instead of the label.
SOURCE_FOR_LABEL.update({NYC: NYC})


def source_for_label(label: str) -> str | None:
    return SOURCE_FOR_LABEL.get(str(label or "").strip())


@dataclass
class Opportunity:
    """A procurement or funding notice in WaterBid's common shape."""

    source: str
    notice_id: str
    title: str
    agency: str
    published: str          # ISO date or ""
    deadline: str           # raw source deadline (may include a time)
    due_date: str           # ISO date or ""
    description: str
    link: str
    naics: str = ""
    kind: str = "Contract"
    issues: list[str] = field(default_factory=list)

    def as_record(self) -> dict:
        """The dictionary stored in the watchlist and shown in tables."""
        return {
            "Source": LABELS[self.source],
            "Type": self.kind,
            "Title": self.title,
            "Agency": self.agency,
            "Published": self.published,
            "Due date": self.due_date or "Not listed",
            "Description": self.description,
            "Notice ID": self.notice_id,
            "Official link": self.link,
            "NAICS": self.naics,
        }


def quality_issues(opportunity: Opportunity, today: date | None = None) -> list[str]:
    """Data-quality problems worth surfacing, without discarding the record."""
    today = today or date.today()
    issues = []
    if not opportunity.notice_id:
        issues.append("No notice ID (cannot be tracked)")
    if not opportunity.agency:
        issues.append("Agency not listed")
    if not opportunity.deadline:
        issues.append("Deadline not listed")
    elif not opportunity.due_date:
        issues.append("Deadline could not be parsed")
    published = parse_date(opportunity.published)
    due = parse_date(opportunity.due_date)
    if published and published > today:
        issues.append("Published date is in the future")
    if published and due and due < published:
        issues.append("Deadline is before the published date")
    return issues


def accept(opportunity: Opportunity, report: ValidationReport) -> Opportunity | None:
    """Apply the common rejection rules and record the outcome."""
    if not opportunity.title and not opportunity.description:
        report.reject("No title or description")
        return None
    opportunity.title = opportunity.title or "Untitled notice"
    opportunity.issues = quality_issues(opportunity)
    report.flag(opportunity.issues)
    report.accepted += 1
    return opportunity


@dataclass
class ValidationReport:
    """Counts of records rejected or flagged while normalizing a batch."""

    source: str
    received: int = 0
    accepted: int = 0
    rejected: dict[str, int] = field(default_factory=dict)
    flagged: dict[str, int] = field(default_factory=dict)

    def reject(self, reason: str) -> None:
        self.rejected[reason] = self.rejected.get(reason, 0) + 1

    def flag(self, issues: list[str]) -> None:
        for issue in issues:
            self.flagged[issue] = self.flagged.get(issue, 0) + 1

    def rows(self) -> list[dict]:
        rows = [{"Source": LABELS.get(self.source, self.source), "Check": reason, "Result": "Excluded", "Records": n}
                for reason, n in sorted(self.rejected.items())]
        rows += [{"Source": LABELS.get(self.source, self.source), "Check": issue, "Result": "Kept, flagged", "Records": n}
                 for issue, n in sorted(self.flagged.items())]
        return rows
