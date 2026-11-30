"""Search stored procurement and grant notices."""

from __future__ import annotations

import streamlit as st

from ui.common import format_timestamp, page_header, sam_api_key, selected_row, show_error, to_csv
from waterbid import collect, db, matching
from waterbid.http import SourceError
from waterbid.monitor import refresh_age_label
from waterbid.search import DEADLINE_FILTERS, SearchCriteria, run_search
from waterbid.sources import GRANTS, LABELS, NYC, SAM

SOURCES = (NYC, SAM, GRANTS)
TABLE_COLUMNS = ["Relevance", "Type", "Title", "Agency", "Due date", "Deadline status", "Days left", "Source"]


def render() -> None:
    page_header("Opportunities", "Environmental contracts and grants from NYC City Record, SAM.gov, and Grants.gov.")

    stats = db.source_stats()
    _source_status(stats)
    _collect_panel()

    if not any(stats.get(s, {}).get("count") for s in SOURCES):
        st.info("No notices have been collected yet. Open **Collect latest notices** above to load data.")
        return

    criteria = _filters()
    try:
        raw = {source: db.load_notices(source) for source in criteria.sources}
        result = run_search(raw, criteria)
    except ValueError as error:
        st.warning(str(error))
        return

    scanned = sum(result.scanned.values())
    accepted = sum(report.accepted for report in result.reports)
    c1, c2, c3 = st.columns(3)
    c1.metric("Notices searched", f"{scanned:,}")
    c2.metric("Valid notices", f"{accepted:,}", help="Notices that passed validation (see Data quality below).")
    c3.metric("Matches", f"{len(result.records):,}")

    _results(result.records)
    _quality(result.reports)


def _source_status(stats: dict) -> None:
    columns = st.columns(len(SOURCES))
    for column, source in zip(columns, SOURCES, strict=True):
        info = stats.get(source, {})
        freshness = refresh_age_label(info.get("last_success"))
        color = {"Current": "green", "Getting old": "orange", "Outdated": "red"}.get(freshness, "gray")
        with column.container(border=True):
            st.markdown(f"**{LABELS[source]}**")
            st.caption(f"{info.get('count', 0):,} stored · updated {format_timestamp(info.get('last_success'))}")
            st.badge(freshness, color=color)


def _collect_panel() -> None:
    with st.expander("Collect latest notices"):
        st.caption("Fetches recent notices from the public APIs and adds them to the local database. "
                   "Existing records are updated, never deleted.")
        chosen = st.multiselect("Sources", SOURCES, default=[NYC, GRANTS], format_func=LABELS.get)
        left, right = st.columns(2)
        nyc_limit = left.slider("NYC notices", 100, 2000, 1000, step=100)
        sam_count = right.slider("SAM.gov notices", 100, 2000, 500, step=100)
        sam_days = left.slider("SAM.gov posting window (days)", 1, 365, 30)
        has_key = bool(sam_api_key())
        if SAM in chosen and not has_key:
            st.warning("SAM.gov needs an API key. Add `SAM_API_KEY` to `.streamlit/secrets.toml` "
                       "or the app's secrets settings.")
        if st.button("Collect now", type="primary", disabled=not chosen):
            _run_collection(chosen, nyc_limit, sam_count, sam_days)


def _run_collection(sources: list[str], nyc_limit: int, sam_count: int, sam_days: int) -> None:
    jobs = {
        NYC: lambda: collect.collect_nyc(nyc_limit),
        SAM: lambda: collect.collect_sam(sam_api_key() or "", sam_count, sam_days),
        GRANTS: lambda: collect.collect_grants(),
    }
    for source in sources:
        with st.spinner(f"Collecting from {LABELS[source]}…"):
            try:
                outcome = jobs[source]()
            except (SourceError, ValueError) as error:
                show_error(error)
                continue
        (st.warning if outcome.warning else st.success)(outcome.describe())
        if outcome.pages:
            with st.expander(f"{LABELS[source]} page log"):
                st.dataframe(outcome.pages, hide_index=True)


def _filters() -> SearchCriteria:
    with st.container(border=True):
        sources = st.pills("Sources", SOURCES, selection_mode="multi", default=list(SOURCES),
                           format_func=LABELS.get)
        c2, c3 = st.columns(2)
        topic = c2.selectbox("Category", [matching.ALL_TOPICS, *matching.TOPICS])
        keyword = c3.text_input("Must include keyword", placeholder="e.g. PFAS, biosolids, pump station",
                                max_chars=100)
        c4, c5 = st.columns(2)
        minimum = c4.selectbox("Minimum relevance", list(matching.MINIMUM_RELEVANCE), index=1,
                               help="Relevance is a keyword and NAICS heuristic, not a verified fit.")
        deadline = c5.selectbox("Deadline", DEADLINE_FILTERS)
    return SearchCriteria(tuple(sources), topic, keyword, minimum, deadline)


def _results(records: list[dict]) -> None:
    if not records:
        st.info("No notices match these filters. Try a broader category or lower the minimum relevance.")
        return

    sort = st.segmented_control("Sort by", ["Relevance", "Deadline", "Newest"], default="Relevance")
    if sort == "Deadline":
        records = sorted(records, key=lambda r: (r["Days left"] is None, r["Days left"] or 0))
    elif sort == "Newest":
        records = sorted(records, key=lambda r: r["Published"] or "", reverse=True)

    event = st.dataframe(
        records, hide_index=True, column_order=TABLE_COLUMNS, on_select="rerun", selection_mode="single-row",
        key="opportunity_table",
        column_config={
            "Title": st.column_config.TextColumn(width="large"),
            "Days left": st.column_config.NumberColumn(format="%d"),
        },
    )
    st.download_button("Download results (CSV)", to_csv(records), "waterbid_opportunities.csv", "text/csv")

    index = selected_row(event)
    if index is None:
        st.caption("Select a row to see details and add it to your watchlist.")
        return
    _details(records[index])


def _details(record: dict) -> None:
    with st.container(border=True):
        st.subheader(record["Title"])
        st.caption(f"{record['Source']} · {record['Agency'] or 'Agency not listed'} · Notice {record['Notice ID'] or 'n/a'}")
        c1, c2, c3 = st.columns(3)
        c1.metric("Due", record["Due date"])
        c2.metric("Published", record["Published"] or "Not listed")
        c3.metric("Relevance", f"{record['Relevance']} ({record['Score']})")
        st.markdown(f"**Why it matched:** {record['Match reasons'] or 'n/a'}")
        if record["NAICS"]:
            st.markdown(f"**NAICS:** {record['NAICS']}")
        if record["Data issues"]:
            st.warning(f"Data issues: {record['Data issues']}")
        st.write(record["Description"])

        left, right = st.columns(2)
        left.link_button("Open official notice", record["Official link"], icon=":material/open_in_new:")
        saved = {(item.get("Source"), item.get("Notice ID")) for item in db.load_watchlist()}
        if (record["Source"], record["Notice ID"]) in saved:
            right.success("On your watchlist")
        elif right.button("Add to watchlist", icon=":material/bookmark_add:", disabled=not record["Notice ID"]):
            try:
                db.save_to_watchlist({k: record[k] for k in (
                    "Source", "Type", "Title", "Agency", "Published", "Due date", "Description",
                    "Notice ID", "Official link", "NAICS", "Relevance", "Score", "Match reasons")})
            except ValueError as error:
                st.error(str(error))
            else:
                st.rerun()
        st.caption("A future deadline does not confirm a notice is still accepting responses. "
                   "Check the official notice and its amendments.")


def _quality(reports) -> None:
    rows = [row for report in reports for row in report.rows()]
    with st.expander("Data quality and filtering"):
        st.caption("Every notice is validated before it is scored. Excluded notices are not shown. "
                   "Flagged notices are shown, with their issues listed in the details.")
        if rows:
            st.dataframe(rows, hide_index=True)
        else:
            st.write("No data-quality problems found.")
