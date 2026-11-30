"""Landing page."""

from __future__ import annotations

import streamlit as st

from ui import navigation
from waterbid import __version__

TOOLS = (
    ("opportunities", "Find open contracts and grants for water and environmental work, "
                      "scored for relevance."),
    ("watchlist", "Track bids you care about. A scheduled monitor rechecks each deadline and alerts you "
                  "when an agency changes it."),
    ("awards", "See who has won similar federal contracts, and for how much."),
    ("facilities", "Look up a discharger's permit limits and violations, or a water system's compliance record."),
    ("spcc", "Screen whether the federal oil spill prevention rule applies to a facility."),
    ("dmr", "Calculate monthly discharge statistics and compare them with permit limits."),
)


def render() -> None:
    st.title("WaterBid")
    st.markdown("Business development and compliance tools for water and environmental professionals, "
                "built on public government data.")

    columns = st.columns(2)
    for index, (name, description) in enumerate(TOOLS):
        with columns[index % 2].container(border=True):
            st.page_link(navigation.PAGES[name])
            st.caption(description)

    st.markdown("**Data sources:** NYC City Record (NYC Open Data), SAM.gov Contract Opportunities, Grants.gov, "
                "USAspending.gov, EPA ECHO, and EPA SDWIS. All are free public sources.")
    st.caption(f"WaterBid {__version__}. Results are preliminary decision support. The official notice, "
               "permit, or regulation always governs.")
