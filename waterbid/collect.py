"""Collect procurement notices from each source into the local database."""

from __future__ import annotations

from dataclasses import dataclass, field

from waterbid import db
from waterbid.sources import GRANTS, LABELS, NYC, SAM, grants, nyc, sam


@dataclass
class CollectResult:
    source: str
    fetched: int = 0
    saved: int = 0
    skipped: int = 0
    warning: str | None = None
    pages: list[dict] = field(default_factory=list)

    @property
    def label(self) -> str:
        return LABELS[self.source]

    def describe(self) -> str:
        text = f"{self.label}: {self.fetched:,} retrieved, {self.saved:,} saved"
        if self.skipped:
            text += f", {self.skipped:,} skipped (no stable ID)"
        return text + (f". {self.warning}" if self.warning else ".")


def collect_nyc(limit: int = 1000) -> CollectResult:
    records = nyc.fetch_recent(limit)
    stored = db.store_notices(NYC, records, nyc.notice_key)
    return CollectResult(NYC, len(records), stored.saved, stored.skipped)


def collect_sam(api_key: str, count: int = 500, days: int = 30) -> CollectResult:
    fetched = sam.fetch_recent(api_key, count, days)
    stored = db.store_notices(SAM, fetched.records, sam.notice_key)
    return CollectResult(SAM, len(fetched.records), stored.saved, stored.skipped,
                         fetched.interruption, fetched.pages)


def collect_grants(keywords=grants.DEFAULT_KEYWORDS, rows: int = 250) -> CollectResult:
    records = grants.search_many(keywords, rows)
    stored = db.store_notices(GRANTS, records, grants.notice_key)
    return CollectResult(GRANTS, len(records), stored.saved, stored.skipped)
