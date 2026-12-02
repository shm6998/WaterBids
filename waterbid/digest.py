"""Daily email of new opportunities matching each Pro user's saved searches."""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field

from waterbid import db
from waterbid.notifications import FOOTER, email_configured, send_email
from waterbid.search import PreparedSource, SearchCriteria, filter_prepared, prepare
from waterbid.sources import GRANTS, NYC, SAM

log = logging.getLogger(__name__)

MAX_ITEMS_PER_SEARCH = 25


@dataclass
class DigestResult:
    emails_sent: int = 0
    searches_seeded: int = 0
    failures: list[str] = field(default_factory=list)

    @property
    def summary(self) -> str:
        text = f"{self.emails_sent} digest email(s) sent, {self.searches_seeded} new saved search(es) baselined"
        return text + (f", {len(self.failures)} failed" if self.failures else "")


def _key(record: dict) -> tuple[str, str]:
    return record["Source"], record["Notice ID"] or record["Title"].casefold()


def run(prepared: list[PreparedSource] | None = None,
        sender: Callable[[str, str, str], None] = send_email) -> DigestResult:
    """Email each Pro user the notices that newly match their saved searches.

    A search's first run only records what already matches, so subscribers
    are never flooded with the whole backlog.
    """
    result = DigestResult()
    searches = [s for s in db.alerting_searches() if s["plan"] == "pro" and s["email"] and s["email_verified"]]
    if not searches:
        return result
    if prepared is None:
        prepared = [prepare(source, db.load_notices(source)) for source in (NYC, SAM, GRANTS)]

    sections: dict[str, list[tuple[dict, list[dict]]]] = defaultdict(list)
    emails: dict[str, str] = {}
    pending_marks: dict[str, list[tuple[int, list]]] = defaultdict(list)
    for search in searches:
        try:
            criteria = SearchCriteria.from_dict(search["criteria"])
        except ValueError as error:
            result.failures.append(f"search {search['id']}: {error}")
            continue
        records = filter_prepared(prepared, criteria).records
        keys = [_key(r) for r in records]
        if search["last_digest_at"] is None:
            db.record_digest(search["id"], keys)
            result.searches_seeded += 1
            continue
        seen = db.digest_seen(search["id"])
        new = [r for r in records if _key(r) not in seen]
        if new:
            sections[search["user_id"]].append((search, new))
            emails[search["user_id"]] = search["email"]
        pending_marks[search["user_id"]].append((search["id"], keys))

    for user_id, user_sections in sections.items():
        if not email_configured() and sender is send_email:
            result.failures.append("email is not configured")
            break
        subject, body = compose(user_sections)
        try:
            sender(emails[user_id], subject, body)
        except Exception as error:  # leave unmarked so tomorrow's run retries
            result.failures.append(f"{user_id}: {type(error).__name__}")
            log.warning("Digest email failed for %s: %s", user_id, error)
            continue
        result.emails_sent += 1
        for search_id, keys in pending_marks.pop(user_id, []):
            db.record_digest(search_id, keys)

    # Users with nothing new: record current matches so later digests stay accurate.
    # Users whose email failed are left unmarked so the next run retries them.
    for user_id, marks in pending_marks.items():
        if user_id not in sections:
            for search_id, keys in marks:
                db.record_digest(search_id, keys)
    return result


def compose(user_sections: list[tuple[dict, list[dict]]]) -> tuple[str, str]:
    total = sum(len(new) for _, new in user_sections)
    subject = f"WaterBid: {total} new opportunit{'y' if total == 1 else 'ies'} for your saved searches"
    lines = []
    for search, new in user_sections:
        new = sorted(new, key=lambda r: -r["Score"])
        lines.append(f"{search['name']}: {len(new)} new")
        lines.append("-" * min(60, len(lines[-1])))
        for record in new[:MAX_ITEMS_PER_SEARCH]:
            due = record["Due date"]
            lines.append(f"* {record['Title']}")
            lines.append(f"  {record['Agency'] or 'Agency not listed'} | {record['Source']} | due {due}")
            lines.append(f"  {record['Official link']}")
        if len(new) > MAX_ITEMS_PER_SEARCH:
            lines.append(f"  ...and {len(new) - MAX_ITEMS_PER_SEARCH} more on WaterBid.")
        lines.append("")
    lines.append("Deadlines and relevance are preliminary. Always check the official notice and its amendments.")
    lines.append("")
    lines.append(FOOTER)
    return subject, "\n".join(lines)
