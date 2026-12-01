"""Regulated facility lookup: NPDES dischargers (ECHO) and public water systems (SDWIS)."""

from __future__ import annotations

from datetime import date, timedelta

import streamlit as st

from ui import navigation
from ui.common import md, page_header, selected_row, show_error, table_key, to_csv
from waterbid.http import SourceError
from waterbid.sources import echo, sdwis
from waterbid.validation import US_STATES

STATES = sorted(US_STATES)


@st.cache_data(ttl=6 * 3600, show_spinner=False)
def _facilities(state, name, city, permit_id):
    return echo.search_facilities(state=state, name=name, city=city, permit_id=permit_id)


@st.cache_data(ttl=6 * 3600, show_spinner=False)
def _effluent(permit_id, start, end):
    return echo.effluent_history(permit_id, start, end)


@st.cache_data(ttl=6 * 3600, show_spinner=False)
def _systems(state, name, city, min_population, system_type):
    return sdwis.search_systems(state, name, city, min_population, system_type)


@st.cache_data(ttl=6 * 3600, show_spinner=False)
def _violations(pwsid):
    return sdwis.violations(pwsid)


def render() -> None:
    page_header("Facility lookup", "Compliance history for wastewater dischargers (EPA ECHO) "
                                   "and drinking water systems (EPA SDWIS).")
    wastewater, drinking = st.tabs(["Wastewater dischargers (NPDES)", "Drinking water systems"])
    with wastewater:
        _npdes()
    with drinking:
        _water_systems()


# ------------------------------------------------------------------ NPDES

def _npdes() -> None:
    with st.form("npdes_search"):
        c1, c2, c3, c4 = st.columns([1, 2, 2, 2])
        state = c1.selectbox("State", STATES, index=STATES.index("NY"))
        name = c2.text_input("Facility name contains")
        city = c3.text_input("City")
        permit = c4.text_input("…or NPDES permit ID", placeholder="NY0026191")
        submitted = st.form_submit_button("Search facilities", type="primary")
    if submitted:
        st.session_state.npdes_query = (state, name.strip(), city.strip(), permit.strip())
    if "npdes_query" not in st.session_state:
        st.caption("Search by name or city within a state, or enter a permit ID.")
        return

    try:
        with st.spinner("Searching EPA ECHO…"):
            facilities = _facilities(*st.session_state.npdes_query)
    except (SourceError, ValueError) as error:
        show_error(error)
        return
    if not facilities:
        st.info("No NPDES facilities match this search.")
        return

    noun = "facility" if len(facilities) == 1 else "facilities"
    st.caption(f"{len(facilities)} {noun}. Compliance figures cover the last 3 to 5 years as reported by ECHO.")
    event = st.dataframe(
        facilities, hide_index=True, on_select="rerun", selection_mode="single-row",
        key=table_key("npdes", st.session_state.npdes_query),
        column_order=["Permit ID", "Facility", "City", "Type", "Major", "Permit status", "Permit expires",
                      "In violation", "Quarters in noncompliance (of 12)", "Formal actions (5 yr)",
                      "Penalties (5 yr)", "ECHO report"],
        column_config={"ECHO report": st.column_config.LinkColumn(display_text="Open")},
    )
    facility = selected_row(event, facilities)
    if facility is None:
        st.caption("Select a facility to see its permit limits and reported discharge values.")
        return
    _npdes_detail(facility)


def _npdes_detail(facility: dict) -> None:
    with st.container(border=True):
        st.subheader(md(facility["Facility"]))
        st.caption(md(f"Permit {facility['Permit ID']} · {facility['City']}, {facility['State']} · "
                   f"{'Major' if facility['Major'] else 'Minor'} discharger"))
        if facility["Latitude"] is not None and facility["Longitude"] is not None:
            st.map([{"lat": facility["Latitude"], "lon": facility["Longitude"]}], zoom=11, height=220)

        today = date.today()
        c1, c2 = st.columns(2)
        start = c1.date_input("DMR history from", today - timedelta(days=365), key="dmr_hist_start")
        end = c2.date_input("to", today, key="dmr_hist_end", max_value=today)
        try:
            with st.spinner("Loading discharge monitoring reports…"):
                history = _effluent(facility["Permit ID"], start, end)
        except (SourceError, ValueError) as error:
            show_error(error)
            return
        if not history:
            st.info("ECHO has no discharge monitoring reports for this permit in that period.")
            return

        limits = echo.current_limits(history)
        exceedances = [row for row in history if row["Exceedance %"]]
        m1, m2, m3 = st.columns(3)
        m1.metric("Reported values", len(history))
        m2.metric("Parameters with limits", len({(r["Outfall"], r["Parameter"]) for r in limits}))
        m3.metric("Limit exceedances", len(exceedances))

        st.markdown("**Current permit limits**")
        event = st.dataframe(limits, hide_index=True, on_select="rerun", selection_mode="single-row",
                             key=table_key("limits", facility["Permit ID"], start, end))
        limit = selected_row(event, limits)
        if limit is not None:
            if st.button(md(f"Use {limit['Parameter']} ({limit['Statistic']}) in the DMR assistant"),
                         icon=":material/calculate:"):
                st.session_state.dmr_prefill = {
                    "facility": facility["Facility"], "permit": facility["Permit ID"],
                    "outfall": limit["Outfall"], "parameter": limit["Parameter"],
                    "unit": limit["Unit"], "statistic": limit["Statistic"], "limit": limit["Limit"],
                }
                navigation.go_to("dmr")

        if exceedances:
            st.markdown("**Exceedances**")
            st.dataframe(exceedances, hide_index=True,
                         column_order=["Period end", "Outfall", "Parameter", "Statistic", "Limit", "Reported",
                                       "Reported unit", "Exceedance %", "Violations"])
        with st.expander("All reported values"):
            st.dataframe(history, hide_index=True)
            st.download_button("Download DMR history (CSV)", to_csv(history),
                               f"{facility['Permit ID']}_dmr_history.csv", "text/csv")


# ------------------------------------------------------------------ SDWIS

def _water_systems() -> None:
    with st.form("sdwis_search"):
        c1, c2, c3 = st.columns([1, 2, 2])
        state = c1.selectbox("State", STATES, index=STATES.index("NY"), key="sdwis_state")
        name = c2.text_input("System name contains", key="sdwis_name")
        city = c3.text_input("City", key="sdwis_city")
        c4, c5 = st.columns(2)
        min_population = c4.number_input("Minimum population served", 0, 10_000_000, 3_300, step=1_000,
                                         help="EPA classifies systems serving more than 3,300 people as medium or larger.")
        system_type = c5.selectbox("System type", ["", *sdwis.SYSTEM_TYPES],
                                   format_func=lambda c: sdwis.SYSTEM_TYPES.get(c, "Any type"))
        submitted = st.form_submit_button("Search water systems", type="primary")
    if submitted:
        st.session_state.sdwis_query = (state, name.strip(), city.strip(), int(min_population), system_type)
    if "sdwis_query" not in st.session_state:
        st.caption("Active public water systems, largest first. Select one to see its violation history.")
        return

    try:
        with st.spinner("Searching EPA SDWIS…"):
            systems = _systems(*st.session_state.sdwis_query)
    except (SourceError, ValueError) as error:
        show_error(error)
        return
    if not systems:
        st.info("No active water systems match this search.")
        return

    st.caption(f"{len(systems)} {'system' if len(systems) == 1 else 'systems'} (up to 100 shown).")
    event = st.dataframe(systems, hide_index=True, on_select="rerun", selection_mode="single-row",
                         key=table_key("sdwis", st.session_state.sdwis_query),
                         column_config={"Population served": st.column_config.NumberColumn(format="localized")})
    system = selected_row(event, systems)
    if system is None:
        st.caption("Select a water system to see its violation history.")
        return

    with st.container(border=True):
        st.subheader(md(system["Name"]))
        st.caption(md(f"{system['PWSID']} · {system['Type']} · {system['Water source']} · "
                   f"serves {system['Population served'] or 0:,} people"))
        try:
            with st.spinner("Loading violations…"):
                records = _violations(system["PWSID"])
        except (SourceError, ValueError) as error:
            show_error(error)
            return
        if not records:
            st.success("No violations on record.")
            return
        health = [r for r in records if r["Health-based"]]
        open_items = [r for r in records if r["Returned to compliance"] == "Not recorded"]
        c1, c2, c3 = st.columns(3)
        c1.metric("Violations", len(records))
        c2.metric("Health-based", len(health))
        c3.metric("No return to compliance recorded", len(open_items))
        st.dataframe(records, hide_index=True)
        st.caption("Codes follow EPA's SDWIS definitions. Health-based violations (MCL, MRDL, and treatment "
                   "technique) are the strongest signal that a system may need treatment upgrades.")
