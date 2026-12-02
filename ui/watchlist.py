"""Tracked opportunities, bid status, deadline changes, and monitoring health."""

from __future__ import annotations

import streamlit as st

from ui.common import (
    flash,
    format_timestamp,
    is_hosted,
    md,
    page_header,
    selected_row,
    show_flashes,
    table_key,
    to_csv,
)
from ui.session import require_user
from waterbid import config, db, ics, monitor
from waterbid.accounts import User
from waterbid.search import deadline_status
from waterbid.sources import LABELS

STATUS_ORDER = {"Due today": 0, "Due within 7 days": 1, "Open": 2, "Not listed": 3, "Closed": 4}
ACTIVE_STATUSES = ("Reviewing", "Preparing bid", "Submitted")
COLUMNS = ["Deadline status", "Days left", "Pipeline status", "Title", "Agency", "Due date", "Verified deadline",
           "Source"]


def _load_items(user: User) -> list[dict]:
    items = []
    for item in db.load_watchlist(user.user_id):
        status, days = deadline_status(item.get("Due date", ""))
        items.append({
            **item,
            "Title": item.get("Title") or "Untitled opportunity",
            "Source": item.get("Source") or "Unknown source",
            "Notice ID": item.get("Notice ID") or "",
            "Pipeline status": item.get("Pipeline status") or db.PIPELINE_STATUSES[0],
            "Deadline status": status,
            "Days left": days,
            "Verified deadline": item.get("Source deadline") or "Not yet verified",
        })
    items.sort(key=lambda i: (STATUS_ORDER[i["Deadline status"]], i["Days left"] or 0))
    return items


def render() -> None:
    hosted = is_hosted()
    page_header("Watchlist", "Opportunities you are tracking. "
                + ("Use Check deadlines now to re-verify deadlines at the source." if hosted
                   else "The monitor rechecks each deadline at the source."))
    show_flashes()
    user = require_user("keep a watchlist")
    if user is None:
        return

    items = _load_items(user)
    counts = db.event_counts(user.user_id)
    active = [i for i in items if i["Pipeline status"] in ACTIVE_STATUSES]
    columns = st.columns(3 if hosted else 4)
    columns[0].metric("Active bids", len(active), help=f"Tracked items marked {', '.join(ACTIVE_STATUSES).lower()}.")
    columns[1].metric("Due within 7 days",
                      sum(i["Deadline status"] in ("Due today", "Due within 7 days") for i in active))
    columns[2].metric("Deadline changes", counts["total"])
    if not hosted:
        columns[3].metric("Alerts pending", counts["pending"])

    if items:
        _table(items, user)
    else:
        st.info("Nothing tracked yet. Select a notice on the Opportunities page and choose **Add to watchlist**.")

    _events(user)
    _health(hosted, user)


def _table(items: list[dict], user: User) -> None:
    view = st.segmented_control("Show", ["Active", "All", "Closed out"], default="Active", key="watch_view") or "Active"
    if view == "Active":
        shown = [i for i in items if i["Pipeline status"] in ACTIVE_STATUSES]
    elif view == "Closed out":
        shown = [i for i in items if i["Pipeline status"] not in ACTIVE_STATUSES]
    else:
        shown = items
    if not shown:
        st.caption("No tracked opportunities in this view.")
        return

    event = st.dataframe(
        shown, hide_index=True, on_select="rerun", selection_mode="single-row",
        key=table_key("watchlist", view, [(i["Source"], i["Notice ID"], i["Pipeline status"]) for i in shown]),
        column_order=COLUMNS,
        column_config={"Title": st.column_config.TextColumn(width="large"),
                       "Days left": st.column_config.NumberColumn(format="%d")},
    )
    left, right = st.columns(2)
    left.download_button("Download watchlist (CSV)", to_csv(shown), "waterbid_watchlist.csv", "text/csv")
    right.download_button("Add deadlines to calendar (.ics)", ics.watchlist_calendar(shown).encode("utf-8"),
                          "waterbid_deadlines.ics", "text/calendar", icon=":material/event:",
                          help="Opens in Outlook, Google Calendar, or Apple Calendar, with a reminder "
                               "three days before each deadline.")

    item = selected_row(event, shown)
    if item is None:
        st.caption("Select a row to update its bid status, add notes, or remove it.")
        return
    _details(item, user)


def _details(item: dict, user: User) -> None:
    with st.container(border=True):
        st.subheader(md(item["Title"]))
        st.caption(md(f"{item['Source']} · Notice {item['Notice ID']} · last verified "
                      f"{format_timestamp(item.get('Source deadline checked'), 'never')}"))
        days, status = item["Days left"], item["Deadline status"]
        if status == "Closed":
            st.error(f"Deadline passed {abs(days)} day(s) ago.")
        elif status in ("Due today", "Due within 7 days"):
            st.warning("Due today." if days == 0 else f"{days} day(s) remaining.")
        elif status == "Open":
            st.success(f"{days} day(s) remaining.")
        else:
            st.info("The source does not list a deadline.")

        key = table_key("track", item["Source"], item["Notice ID"])
        with st.form(key):
            pipeline = st.selectbox("Bid status", db.PIPELINE_STATUSES,
                                    index=db.PIPELINE_STATUSES.index(item["Pipeline status"]))
            notes = st.text_area("Notes", item.get("Notes") or "", max_chars=db.MAX_NOTES_LENGTH,
                                 placeholder="Team assignments, pre-bid meeting, questions for the agency…")
            if st.form_submit_button("Save", type="primary"):
                try:
                    db.update_watchlist_tracking(user.user_id, item["Source"], item["Notice ID"], pipeline, notes)
                except ValueError as error:
                    st.error(str(error))
                else:
                    flash("success", "Saved.")
                    st.rerun()

        with st.expander("Description"):
            st.markdown(md(item.get("Description") or "No description saved."))
        left, right = st.columns(2)
        if item.get("Official link"):
            left.link_button("Open official notice", item["Official link"], icon=":material/open_in_new:")
        if right.button("Remove from watchlist", icon=":material/delete:", key=f"remove_{key}"):
            db.remove_from_watchlist(user.user_id, item["Source"], item["Notice ID"])
            flash("info", f"Removed: {md(item['Title'])}")
            st.rerun()


def _events(user: User) -> None:
    events = db.recent_events(user.user_id)
    st.subheader("Deadline changes")
    if not events:
        st.caption("No deadline changes have been detected.")
        return
    st.dataframe([{
        "Detected": format_timestamp(e["detected_at"]), "Title": e["title"], "Notice": e["notice_id"],
        "Previous deadline": e["previous_deadline"], "New deadline": e["current_deadline"],
        "Alert": "Delivered" if e["notified"] else "Pending",
    } for e in events], hide_index=True)


def _health(hosted: bool, user: User) -> None:
    st.subheader("Data freshness" if hosted else "Monitoring health")
    stats = db.source_stats()
    columns = st.columns(len(LABELS))
    for column, (source, label) in zip(columns, LABELS.items(), strict=True):
        info = stats.get(source, {})
        column.metric(label, monitor.refresh_age_label(info.get("last_success")),
                      help=f"Last successful refresh: {format_timestamp(info.get('last_success'))}")

    run = monitor.last_run_status()
    if run["status"] == "No history":
        if not hosted:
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
            results = monitor.run(deliver=False, user_id=user.user_id)
        for result in results:
            flash("success" if result.succeeded else "warning", f"{result.stage}: {result.summary}")
        st.rerun()
