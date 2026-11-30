"""Tracked opportunities, deadline changes, and monitoring health."""

from __future__ import annotations

import streamlit as st

from ui.common import format_timestamp, page_header, selected_row, to_csv
from waterbid import config, db, monitor
from waterbid.search import deadline_status
from waterbid.sources import LABELS

STATUS_ORDER = {"Due today": 0, "Due within 7 days": 1, "Open": 2, "Not listed": 3, "Closed": 4}


def render() -> None:
    page_header("Watchlist", "Opportunities you are tracking. The monitor rechecks each deadline at the source.")

    items = []
    for item in db.load_watchlist():
        status, days = deadline_status(item.get("Due date", ""))
        items.append({**item, "Deadline status": status, "Days left": days,
                      "Verified deadline": item.get("Source deadline") or "Not yet verified"})
    items.sort(key=lambda i: (STATUS_ORDER[i["Deadline status"]], i["Days left"] or 0))

    counts = db.event_counts()
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Tracked", len(items))
    c2.metric("Due within 7 days", sum(i["Deadline status"] in ("Due today", "Due within 7 days") for i in items))
    c3.metric("Deadline changes", counts["total"])
    c4.metric("Alerts pending", counts["pending"])

    if items:
        _table(items)
    else:
        st.info("Nothing tracked yet. Select a notice on the Opportunities page and choose **Add to watchlist**.")

    _events()
    _health()


def _table(items: list[dict]) -> None:
    event = st.dataframe(
        items, hide_index=True, on_select="rerun", selection_mode="single-row", key="watchlist_table",
        column_order=["Deadline status", "Days left", "Title", "Agency", "Due date", "Verified deadline", "Source"],
        column_config={"Title": st.column_config.TextColumn(width="large"),
                       "Days left": st.column_config.NumberColumn(format="%d")},
    )
    st.download_button("Download watchlist (CSV)", to_csv(items), "waterbid_watchlist.csv", "text/csv")

    index = selected_row(event)
    if index is None:
        return
    item = items[index]
    with st.container(border=True):
        st.subheader(item["Title"])
        st.caption(f"{item['Source']} · Notice {item['Notice ID']} · "
                   f"last verified {format_timestamp(item.get('Source deadline checked'), 'never')}")
        days, status = item["Days left"], item["Deadline status"]
        if status == "Closed":
            st.error(f"Deadline passed {abs(days)} day(s) ago.")
        elif status in ("Due today", "Due within 7 days"):
            st.warning("Due today." if days == 0 else f"{days} day(s) remaining.")
        elif status == "Open":
            st.success(f"{days} day(s) remaining.")
        else:
            st.info("The source does not list a deadline.")
        st.write(item.get("Description") or "")
        left, right = st.columns(2)
        if item.get("Official link"):
            left.link_button("Open official notice", item["Official link"], icon=":material/open_in_new:")
        if right.button("Remove from watchlist", icon=":material/delete:"):
            db.remove_from_watchlist(item["Source"], item["Notice ID"])
            st.rerun()


def _events() -> None:
    events = db.recent_events()
    st.subheader("Deadline changes")
    if not events:
        st.caption("No deadline changes have been detected.")
        return
    st.dataframe([{
        "Detected": format_timestamp(e["detected_at"]), "Title": e["title"], "Notice": e["notice_id"],
        "Previous deadline": e["previous_deadline"], "New deadline": e["current_deadline"],
        "Alert": "Delivered" if e["notified"] else "Pending",
    } for e in events], hide_index=True)


def _health() -> None:
    st.subheader("Monitoring health")
    stats = db.source_stats()
    columns = st.columns(len(LABELS))
    for column, (source, label) in zip(columns, LABELS.items(), strict=True):
        info = stats.get(source, {})
        column.metric(label, monitor.refresh_age_label(info.get("last_success")),
                      help=f"Last successful refresh: {format_timestamp(info.get('last_success'))}")

    run = monitor.last_run_status()
    if run["status"] == "No history":
        st.info("The monitor has not run yet. Schedule `python -m scripts.monitor` or run it below.")
    else:
        message = f"Last run {format_timestamp(run['finished_at'])} ({run['age'].lower()}): {run['status'].lower()}."
        (st.success if run["status"] == "Successful" else st.warning)(message)
        with st.expander("Stage results"):
            st.dataframe([{"Stage": s["stage"], "Result": "OK" if s["succeeded"] else "Failed",
                           "Summary": s["summary"]} for s in run["stages"]], hide_index=True)

    st.caption(f"Deadlines are only verified from records collected within {config.RECORD_FRESHNESS_HOURS} hours. "
               "An unmatched or stale record is never treated as a change.")
    if st.button("Check deadlines now", icon=":material/sync:",
                 help="Refreshes tracked notices and records any deadline changes. "
                      "Alerts are sent by the scheduled monitor."):
        with st.spinner("Refreshing tracked notices…"):
            results = monitor.run(deliver=False)
        for result in results:
            (st.success if result.succeeded else st.warning)(f"{result.stage}: {result.summary}")
