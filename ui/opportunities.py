"""Search stored procurement and grant notices."""

from __future__ import annotations

import streamlit as st

from ui.common import (
    flash,
    format_timestamp,
    md,
    page_header,
    remember,
    sam_api_key,
    selected_row,
    show_flashes,
    store,
    table_key,
    to_csv,
)
from ui.session import current_user, pro_upsell, sign_in_button
from waterbid import collect, db, matching
from waterbid.accounts import User
from waterbid.http import SourceError
from waterbid.monitor import refresh_age_label
from waterbid.search import DEADLINE_FILTERS, PreparedSource, SearchCriteria, filter_prepared, prepare
from waterbid.sources import GRANTS, LABELS, NYC, SAM

SOURCES = (NYC, SAM, GRANTS)
TABLE_COLUMNS = ["Relevance", "Type", "Title", "Agency", "Due date", "Deadline status", "Days left", "Source"]
SORTS = ("Relevance", "Deadline", "Newest")
WATCH_FIELDS = ("Source", "Type", "Title", "Agency", "Published", "Due date", "Description",
                "Notice ID", "Official link", "NAICS", "Relevance", "Score", "Match reasons")


@st.cache_resource(max_entries=6, show_spinner="Preparing notices…")
def _prepared(source: str, version: tuple) -> PreparedSource:
    """Normalize and analyze a source once per data version (see db.data_version)."""
    return prepare(source, db.load_notices(source))


def prepared_sources(sources) -> list[PreparedSource]:
    return [_prepared(source, db.data_version(source)) for source in sources]


def render() -> None:
    page_header("Opportunities", "Environmental contracts and grants from NYC City Record, SAM.gov, and Grants.gov.")
    show_flashes()

    user = current_user()
    stats = db.source_stats()
    _source_status(stats)
    if user is not None and user.is_admin:
        _collect_panel()
    else:
        st.caption("Notices are refreshed automatically every morning.")

    if not any(stats.get(s, {}).get("count") for s in SOURCES):
        st.info("No notices have been collected yet."
                + (" Open **Collect latest notices** above to load data." if user and user.is_admin else
                   " Please check back soon."))
        return

    criteria, sort = _filters()
    _saved_search_bar(user, criteria)
    try:
        result = filter_prepared(prepared_sources(criteria.sources), criteria)
    except ValueError as error:
        st.warning(str(error))
        return

    scanned = sum(result.scanned.values())
    accepted = sum(report.accepted for report in result.reports)
    c1, c2, c3 = st.columns(3)
    c1.metric("Notices searched", f"{scanned:,}")
    c2.metric("Valid notices", f"{accepted:,}", help="Notices that passed validation (see Data quality below).")
    c3.metric("Matches", f"{len(result.records):,}")

    _results(result.records, criteria, sort, user)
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
        st.caption("Fetches recent notices from the public APIs and adds them to the database. "
                   "Existing records are updated, never deleted.")
        chosen = st.multiselect("Sources", SOURCES, default=[NYC, GRANTS], format_func=LABELS.get,
                                key="collect_sources")
        left, right = st.columns(2)
        nyc_limit = left.slider("NYC notices", 100, 2000, 1000, step=100)
        sam_count = right.slider("SAM.gov notices", 100, 2000, 500, step=100,
                                 help="Each 100 notices uses one of your SAM.gov key's daily requests.")
        sam_days = left.slider("SAM.gov posting window (days)", 1, 365, 30)
        if SAM in chosen and not sam_api_key():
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
                flash("warning", f"{LABELS[source]}: {error}")
                continue
        flash("warning" if outcome.warning else "success", outcome.describe())
    # Rerun so the source cards and results reflect the new data.
    st.rerun()


def _filters() -> tuple[SearchCriteria, str]:
    with st.container(border=True):
        remember("opp_sources", list(SOURCES))
        sources = st.pills("Sources", SOURCES, selection_mode="multi", format_func=LABELS.get,
                           key="opp_sources", on_change=store, args=("opp_sources",))
        c2, c3 = st.columns(2)
        remember("opp_topic", matching.ALL_TOPICS)
        topic = c2.selectbox("Category", [matching.ALL_TOPICS, *matching.TOPICS], key="opp_topic",
                             on_change=store, args=("opp_topic",))
        remember("opp_keyword", "")
        keyword = c3.text_input("Must include keyword", placeholder="e.g. PFAS, biosolids, pump station",
                                max_chars=100, key="opp_keyword", on_change=store, args=("opp_keyword",))
        c4, c5, c6 = st.columns([2, 2, 2])
        remember("opp_minimum", "Medium or higher")
        minimum = c4.selectbox("Minimum relevance", list(matching.MINIMUM_RELEVANCE), key="opp_minimum",
                               on_change=store, args=("opp_minimum",),
                               help="Relevance is a keyword and NAICS heuristic, not a verified fit.")
        remember("opp_deadline", DEADLINE_FILTERS[0])
        deadline = c5.selectbox("Deadline", DEADLINE_FILTERS, key="opp_deadline",
                                on_change=store, args=("opp_deadline",))
        remember("opp_sort", SORTS[0])
        sort = c6.selectbox("Sort by", SORTS, key="opp_sort", on_change=store, args=("opp_sort",))
    return SearchCriteria(tuple(sources or ()), topic, keyword, minimum, deadline), sort


def _results(records: list[dict], criteria: SearchCriteria, sort: str, user: User | None) -> None:
    if not records:
        st.info("No notices match these filters. Try a broader category or lower the minimum relevance.")
        return

    if sort == "Deadline":
        records = sorted(records, key=lambda r: (r["Days left"] is None, r["Days left"] or 0))
    elif sort == "Newest":
        records = sorted(records, key=lambda r: r["Published"] or "", reverse=True)

    event = st.dataframe(
        records, hide_index=True, column_order=TABLE_COLUMNS, on_select="rerun", selection_mode="single-row",
        key=table_key("opportunities", criteria, sort, len(records)),
        column_config={
            "Title": st.column_config.TextColumn(width="large"),
            "Days left": st.column_config.NumberColumn(format="%d"),
        },
    )
    st.download_button("Download results (CSV)", to_csv(records), "waterbid_opportunities.csv", "text/csv")

    record = selected_row(event, records)
    if record is None:
        st.caption("Select a row to see details and add it to your watchlist.")
        return
    _details(record, user)


def _details(record: dict, user: User | None) -> None:
    with st.container(border=True):
        st.subheader(md(record["Title"]))
        st.caption(md(f"{record['Source']} · {record['Agency'] or 'Agency not listed'} · "
                      f"Notice {record['Notice ID'] or 'n/a'}"))
        c1, c2, c3 = st.columns(3)
        days = record["Days left"]
        c1.metric("Due", record["Due date"],
                  delta=None if days is None else ("Closed" if days < 0 else f"{days} days left"),
                  delta_color="off")
        c2.metric("Published", record["Published"] or "Not listed")
        c3.metric("Relevance", f"{record['Relevance']} ({record['Score']})")
        st.markdown(f"**Why it matched:** {md(record['Match reasons'] or 'n/a')}")
        if record["NAICS"]:
            st.markdown(f"**NAICS:** {md(record['NAICS'])}")
        if record["Data issues"]:
            st.warning(f"Data issues: {md(record['Data issues'])}")
        st.markdown(md(record["Description"]))

        left, right = st.columns(2)
        left.link_button("Open official notice", record["Official link"], icon=":material/open_in_new:")
        if user is None:
            with right:
                sign_in_button("Sign in to track this", key="sign_in_track")
        elif (record["Source"], record["Notice ID"]) in {
                (item.get("Source"), item.get("Notice ID")) for item in db.load_watchlist(user.user_id)}:
            right.success("On your watchlist")
        elif right.button("Add to watchlist", icon=":material/bookmark_add:", disabled=not record["Notice ID"],
                          help=None if record["Notice ID"] else "This notice has no ID, so it can't be tracked."):
            try:
                db.save_to_watchlist(user.user_id, {k: record[k] for k in WATCH_FIELDS})
            except ValueError as error:
                st.error(str(error))
            else:
                flash("success", f"Added to your watchlist: {md(record['Title'])}")
                st.rerun()
        st.caption("A future deadline does not confirm a notice is still accepting responses. "
                   "Check the official notice and its amendments.")


FILTER_KEYS = {"sources": "opp_sources", "topic": "opp_topic", "keyword": "opp_keyword",
               "minimum_relevance": "opp_minimum", "deadline_filter": "opp_deadline"}


def _apply_saved_search(user_id: str) -> None:
    """Load a saved search into the filters (runs before the widgets are rebuilt)."""
    choice = st.session_state.get("opp_saved_choice")
    match = next((s for s in db.list_saved_searches(user_id) if s["id"] == choice), None)
    if match is None:
        return
    try:
        criteria = SearchCriteria.from_dict(match["criteria"]).to_dict()
    except ValueError:
        return
    for field, key in FILTER_KEYS.items():
        st.session_state[key] = criteria[field]
        st.session_state[f"_kept_{key}"] = criteria[field]


def _saved_search_bar(user: User | None, criteria: SearchCriteria) -> None:
    if user is None:
        return
    searches = db.list_saved_searches(user.user_id)
    left, right = st.columns([3, 2])
    if searches:
        names = {s["id"]: s["name"] for s in searches}
        left.selectbox("Saved searches", list(names), format_func=names.get, index=None,
                       placeholder="Load a saved search…", key="opp_saved_choice",
                       on_change=_apply_saved_search, args=(user.user_id,))
    with right.popover("Save this search", icon=":material/bookmark_add:", width="stretch"):
        if not user.is_pro:
            pro_upsell("Saved searches with daily email")
            return
        name = st.text_input("Name", max_chars=80, placeholder="e.g. NY wastewater and PFAS")
        alerts = st.checkbox("Email me new matches every morning", value=True)
        if st.button("Save", type="primary"):
            try:
                db.create_saved_search(user.user_id, name, criteria.to_dict(), alerts)
            except ValueError as error:
                st.error(str(error))
            else:
                flash("success", f"Saved search created: {md(name)}")
                st.rerun()


def _quality(reports) -> None:
    rows = [row for report in reports for row in report.rows()]
    with st.expander("Data quality and filtering"):
        st.caption("Every notice is validated before it is scored. Excluded notices are not shown. "
                   "Flagged notices are shown, with their issues listed in the details.")
        if rows:
            st.dataframe(rows, hide_index=True)
        else:
            st.write("No data-quality problems found.")
