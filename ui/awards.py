"""Past federal contract awards: who wins this work and for how much."""

from __future__ import annotations

from datetime import date, timedelta

import streamlit as st

from ui.common import page_header, show_error, to_csv
from waterbid.http import SourceError
from waterbid.sources import usaspending
from waterbid.validation import US_STATES

NAICS_OPTIONS = {
    "221310": "Water supply and irrigation systems",
    "221320": "Sewage treatment facilities",
    "237110": "Water and sewer line construction",
    "237990": "Other heavy and civil engineering",
    "541330": "Engineering services",
    "541380": "Testing laboratories",
    "541620": "Environmental consulting",
    "562211": "Hazardous waste treatment and disposal",
    "562910": "Remediation services",
}


@st.cache_data(ttl=6 * 3600, show_spinner=False)
def _search(query: usaspending.AwardQuery, page: int):
    return usaspending.search_awards(query, limit=50, page=page), usaspending.top_recipients(query)


def render() -> None:
    page_header("Award history", "Federal contract awards from USAspending.gov, largest first. "
                                 "Use it to size the market and see who wins similar work.")

    with st.form("award_search"):
        naics = st.multiselect("Industry (NAICS)", list(NAICS_OPTIONS), default=["221320", "562910"],
                               format_func=lambda c: f"{c} · {NAICS_OPTIONS[c]}")
        c1, c2, c3, c4 = st.columns([1, 1, 1, 2])
        today = date.today()
        start = c1.date_input("From", today - timedelta(days=365), min_value=usaspending.EARLIEST_DATE,
                              max_value=today)
        end = c2.date_input("To", today, min_value=usaspending.EARLIEST_DATE, max_value=today)
        state = c3.selectbox("Place of performance", ["All states", *sorted(US_STATES)])
        keyword = c4.text_input("Keyword (optional)", placeholder="e.g. lagoon, PFAS, outfall", max_chars=60)
        submitted = st.form_submit_button("Search awards", type="primary")

    if not submitted and "award_query" not in st.session_state:
        st.caption("Choose filters and select **Search awards**.")
        return
    if submitted:
        st.session_state.award_query = usaspending.AwardQuery(
            tuple(naics), start, end, None if state == "All states" else state, keyword)
        st.session_state.award_page = 1

    query = st.session_state.award_query
    page = st.session_state.get("award_page", 1)
    try:
        with st.spinner("Searching USAspending.gov…"):
            (awards, has_more), recipients = _search(query, page)
    except (SourceError, ValueError) as error:
        show_error(error)
        return

    if not awards:
        st.info("No contract awards match these filters.")
        return

    total = sum(r["Obligated amount"] for r in recipients)
    c1, c2 = st.columns(2)
    c1.metric("Obligated to top 10 recipients", f"${total:,.0f}", help="Obligations within the selected dates.")
    c2.metric("Largest award (lifetime value)", f"${awards[0]['Amount']:,.0f}",
              help="Total obligated over the award's life, which can extend beyond the selected dates.")

    st.subheader("Top recipients in this period")
    chart = [{**r, "Recipient": r["Recipient"].title()} for r in recipients]
    st.bar_chart(chart, x="Recipient", y="Obligated amount", horizontal=True, sort="-Obligated amount",
                 x_label="", y_label="Obligated ($)", height=360)

    st.subheader(f"Awards (page {page})")
    st.dataframe(awards, hide_index=True, column_config={
        "Amount": st.column_config.NumberColumn(format="dollar"),
        "Description": st.column_config.TextColumn(width="large"),
        "Link": st.column_config.LinkColumn(display_text="View"),
    })
    left, middle, right = st.columns([1, 1, 3])
    if left.button("Previous page", disabled=page == 1):
        st.session_state.award_page = page - 1
        st.rerun()
    if middle.button("Next page", disabled=not has_more):
        st.session_state.award_page = page + 1
        st.rerun()
    right.download_button("Download this page (CSV)", to_csv(awards), "waterbid_awards.csv", "text/csv")
    st.caption("Amounts are total obligations recorded on each award and may span several years. "
               "Recipient totals cover the selected period only.")
