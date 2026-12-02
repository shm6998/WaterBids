"""Landing page: what needs attention today, and a map of the tools."""

from __future__ import annotations

import streamlit as st

from ui import navigation
from ui.common import format_timestamp, is_hosted, md
from ui.session import current_user
from waterbid import __version__, db, monitor
from waterbid.search import SearchCriteria, deadline_status, filter_prepared
from waterbid.sources import GRANTS, NYC, SAM

TOOLS = (
    ("opportunities", "Find open contracts and grants for water and environmental work, scored for relevance."),
    ("watchlist", "Track bids through submission. A scheduled monitor alerts you when an agency changes a deadline."),
    ("awards", "See who has won similar federal contracts, and for how much."),
    ("facilities", "Look up a discharger's permit limits and violations, or a water system's compliance record."),
    ("spcc", "Screen whether the federal oil spill prevention rule applies to a facility."),
    ("dmr", "Calculate monthly discharge statistics, import lab results, and compare with permit limits."),
)
ACTIVE = ("Reviewing", "Preparing bid", "Submitted")


def render() -> None:
    st.title("WaterBid")
    st.markdown("Business development and compliance tools for water and environmental professionals, "
                "built on public government data.")

    stats = db.source_stats()
    if not any(info.get("count") for info in stats.values()):
        _getting_started()
    else:
        _today(stats)

    st.subheader("Tools")
    columns = st.columns(2)
    for index, (name, description) in enumerate(TOOLS):
        with columns[index % 2].container(border=True, height="stretch"):
            st.page_link(navigation.PAGES[name])
            st.caption(description)

    st.caption(f"WaterBid {__version__}. Data from NYC Open Data, SAM.gov, Grants.gov, USAspending.gov, "
               "EPA ECHO, and EPA SDWIS. Results are preliminary decision support; the official notice, "
               "permit, or regulation always governs.")


def _today(stats: dict) -> None:
    from ui.opportunities import prepared_sources  # shares the cached search index

    sources = tuple(s for s in (NYC, SAM, GRANTS) if stats.get(s, {}).get("count"))
    result = filter_prepared(prepared_sources(sources), SearchCriteria(sources=sources, deadline_filter="Open only"))
    closing = [r for r in result.records if r["Days left"] is not None and r["Days left"] <= 7]

    user = current_user()
    tracked = []
    for item in db.load_watchlist(user.user_id) if user else []:
        if (item.get("Pipeline status") or "Reviewing") in ACTIVE:
            status, days = deadline_status(item.get("Due date", ""))
            tracked.append((days, item))
    due_soon = sorted((d, i) for d, i in tracked if d is not None and 0 <= d <= 7)

    run = monitor.last_run_status()
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Open now", f"{len(result.records):,}", help="Medium or higher relevance, deadline still open.")
    c2.metric("Closing within 7 days", len(closing))
    c3.metric("Active bids", len(tracked))
    if is_hosted():
        latest = max((info.get("last_success") or "" for info in stats.values()), default="")
        c4.metric("Data updated", monitor.refresh_age_label(latest) if latest else "Never",
                  help=f"Most recent collection: {format_timestamp(latest, 'never')}")
    else:
        c4.metric("Deadline monitor", run["age"] if run["status"] != "No history" else "Not run",
                  help=f"Last run: {format_timestamp(run['finished_at'], 'never')}")

    if due_soon:
        with st.container(border=True):
            st.markdown("**Your bids due this week**")
            for days, item in due_soon[:5]:
                when = "today" if days == 0 else f"in {days} day{'s' if days != 1 else ''}"
                st.markdown(f"- {md(item.get('Title') or 'Untitled')}, due **{when}**")
            st.page_link(navigation.PAGES["watchlist"], label="Open watchlist", icon=":material/arrow_forward:")
    if run["status"] == "Completed with errors" and not is_hosted():
        st.warning("The last deadline monitor run had errors. See **Watchlist → Monitoring health**.")


def _getting_started() -> None:
    with st.container(border=True):
        st.markdown("**Getting started**")
        user = current_user()
        first = ("Open **Opportunities** and use **Collect latest notices** to load current contracts and grants."
                 if user is not None and user.is_admin else
                 "Open **Opportunities** to browse current contracts and grants (refreshed every morning).")
        st.markdown(f"1. {first}\n2. Add promising notices to your **Watchlist** to track deadlines and bid status.\n"
                    "3. Use **Facility lookup**, **SPCC screening**, and the **DMR assistant** for compliance work. "
                    "They work right away.")
        st.page_link(navigation.PAGES["opportunities"], label="Go to Opportunities", icon=":material/arrow_forward:")
