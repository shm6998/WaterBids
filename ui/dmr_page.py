"""Discharge Monitoring Report calculations."""

from __future__ import annotations

from datetime import date, timedelta

import streamlit as st

from ui.common import PRELIMINARY, md, page_header, table_key, to_csv
from waterbid import dmr, reports

ECHO_AVERAGE_STATISTICS = {"MO AVG", "30DA AVG", "AVERAGE", "MO AV MN", "WKLY AVG", "7 DA AVG"}
ECHO_MAXIMUM_STATISTICS = {"DAILY MX", "DAILY MAX", "INST MAX", "MAXIMUM"}
ECHO_UNITS = {"lb/d": "lb/day", "ug/L": "µg/L", "mg/l": "mg/L"}

DEFAULTS = {"dmr_unit": "mg/L", "dmr_use_avg": True, "dmr_avg_limit": 30.0, "dmr_use_max": True,
            "dmr_max_limit": 45.0}


def _apply_prefill() -> None:
    """Fill fields from a permit limit chosen on the Facility lookup page."""
    prefill = st.session_state.pop("dmr_prefill", None)
    if not prefill:
        return
    st.session_state.dmr_facility = prefill["facility"]
    st.session_state.dmr_permit = prefill["permit"]
    st.session_state.dmr_outfall = prefill["outfall"]
    st.session_state.dmr_parameter = prefill["parameter"]
    unit = ECHO_UNITS.get(prefill["unit"], prefill["unit"])
    st.session_state.dmr_unit = unit if unit in dmr.CONCENTRATION_UNITS else "Other"
    statistic = prefill["statistic"].upper()
    if statistic in ECHO_AVERAGE_STATISTICS:
        st.session_state.dmr_use_avg, st.session_state.dmr_avg_limit = True, float(prefill["limit"])
    elif statistic in ECHO_MAXIMUM_STATISTICS:
        st.session_state.dmr_use_max, st.session_state.dmr_max_limit = True, float(prefill["limit"])
    st.session_state.dmr_prefill_note = (f"Loaded from EPA ECHO: {prefill['parameter']} "
                                         f"{prefill['statistic']} limit {prefill['limit']:g} {prefill['unit']}.")


def render() -> None:
    page_header("DMR assistant", "Monthly statistics, permit-limit comparisons, and loading for wastewater "
                                 "discharge monitoring data.")
    st.info(PRELIMINARY)
    for key, value in DEFAULTS.items():
        st.session_state.setdefault(key, value)
    _apply_prefill()
    if note := st.session_state.pop("dmr_prefill_note", None):
        st.success(note)

    with st.expander("Facility and permit", expanded=True):
        c1, c2, c3 = st.columns(3)
        facility = c1.text_input("Facility name", key="dmr_facility", max_chars=120)
        permit = c2.text_input("NPDES / SPDES permit number", key="dmr_permit", placeholder="NY0000000", max_chars=20)
        outfall = c3.text_input("Outfall / monitoring location", key="dmr_outfall", placeholder="001", max_chars=20)
        contact = st.text_input("Reporting contact", key="dmr_contact", max_chars=120)

    st.subheader("Parameter and permit requirements")
    c1, c2, c3 = st.columns(3)
    parameter = c1.text_input("Parameter", key="dmr_parameter", placeholder="BOD5, TSS, ammonia…", max_chars=80)
    unit = c2.selectbox("Result unit", dmr.CONCENTRATION_UNITS, key="dmr_unit")
    st.session_state.setdefault("dmr_month", date.today().replace(day=1) - timedelta(days=1))
    month = c3.date_input("Reporting month", key="dmr_month", help="Pick any day in the month being reported.")
    period_start, period_end = dmr.month_bounds(month)

    c1, c2 = st.columns(2)
    method = c1.selectbox("Averaging method required by the permit", dmr.AVERAGING_METHODS)
    statistic = c2.selectbox("Reported statistic", dmr.REPORTING_STATISTICS)

    c1, c2 = st.columns(2)
    use_avg = c1.checkbox("Average limit applies", key="dmr_use_avg")
    avg_limit = c1.number_input("Average limit", min_value=0.0, step=1.0, format="%.3f", key="dmr_avg_limit",
                                disabled=not use_avg)
    use_max = c2.checkbox("Maximum limit applies", key="dmr_use_max")
    max_limit = c2.number_input("Maximum limit", min_value=0.0, step=1.0, format="%.3f", key="dmr_max_limit",
                                disabled=not use_max)

    st.subheader("Monitoring results")
    c1, c2 = st.columns([1, 2])
    flow_unit = c1.selectbox("Flow unit", dmr.FLOW_UNITS, help="Every flow value must use this unit.")
    with c2:
        _upload_panel()
    uploaded = st.session_state.get("dmr_uploaded")
    st.caption(f"Samples must fall between {period_start:%B %d} and {period_end:%B %d, %Y}. Flow and duration are "
               "only needed for flow-weighted methods.")
    rows = st.data_editor(
        uploaded or _example_rows(period_start), num_rows="dynamic",
        key=table_key("dmr_samples", period_start, st.session_state.get("dmr_upload_id")),
        column_config={
            "Sample Date": st.column_config.DateColumn(required=True, format="YYYY-MM-DD",
                                                       min_value=period_start, max_value=period_end),
            "Result": st.column_config.NumberColumn(f"Result ({unit})", required=True, format="%.3f"),
            "Flow": st.column_config.NumberColumn(f"Flow ({flow_unit})", min_value=0.0, format="%.3f"),
            "Duration (hours)": st.column_config.NumberColumn("Duration (h)", min_value=0.0, max_value=744.0,
                                                              format="%.2f"),
            "Qualifier": st.column_config.SelectboxColumn(options=dmr.QUALIFIERS, required=True),
            "DL": st.column_config.NumberColumn("Detection limit", min_value=0.0, format="%.3f"),
            "RL": st.column_config.NumberColumn("Reporting limit", min_value=0.0, format="%.3f"),
        },
    )

    try:
        samples = dmr.validate_samples(rows, period_start, period_end)
    except ValueError as error:
        st.error("Fix these entries before results can be calculated:")
        for line in str(error).splitlines():
            st.markdown(f"- {md(line)}")
        return

    _results(samples, facility, permit, outfall, contact, parameter, unit, flow_unit, period_start, period_end,
             method, statistic, avg_limit if use_avg else None, max_limit if use_max else None)


def _on_upload() -> None:
    upload = st.session_state.get("dmr_file")
    if upload is None:
        st.session_state.pop("dmr_uploaded", None)
        st.session_state.pop("dmr_upload_id", None)
        return
    try:
        rows = dmr.samples_from_csv(upload.getvalue())
    except ValueError as error:
        st.session_state.dmr_upload_error = str(error)
        st.session_state.pop("dmr_uploaded", None)
        return
    st.session_state.pop("dmr_upload_error", None)
    st.session_state.dmr_uploaded = rows
    st.session_state.dmr_upload_id = f"{upload.name}:{upload.size}"
    dates = sorted(r["Sample Date"] for r in rows if r["Sample Date"])
    if dates:
        st.session_state.dmr_month = dates[0]


def _upload_panel() -> None:
    with st.popover("Import lab results (CSV)", icon=":material/upload_file:", width="stretch"):
        st.file_uploader("Lab results CSV", type=["csv"], key="dmr_file", on_change=_on_upload,
                         help="Columns: Sample Date and Result (required), plus Flow, Duration (hours), "
                              "Qualifier, DL, RL. ND and <value results are flagged as nondetects.")
        st.download_button("Download template", dmr.CSV_TEMPLATE, "waterbid_lab_results_template.csv", "text/csv")
    if error := st.session_state.get("dmr_upload_error"):
        st.error(f"Could not import the file: {error}")
    elif rows := st.session_state.get("dmr_uploaded"):
        st.caption(f"Imported {len(rows)} sample(s). The reporting month was set from the first sample date.")


def _example_rows(start: date) -> list[dict]:
    return [{"Sample Date": start + timedelta(days=offset), "Result": result, "Flow": None,
             "Duration (hours)": None, "Qualifier": "Detected", "DL": None, "RL": None}
            for offset, result in ((0, 12.0), (2, 15.0), (4, 18.0), (6, 20.0), (8, 25.0))]


def _results(samples, facility, permit, outfall, contact, parameter, unit, flow_unit, period_start, period_end,
             method, statistic, avg_limit, max_limit) -> None:
    stats = dmr.summary_statistics([s.result for s in samples])
    daily = dmr.daily_statistics(samples)

    method_result = method_error = None
    try:
        method_result = dmr.calculate_average(samples, method)
    except ValueError as error:
        method_error = str(error)
    try:
        statistic_value, statistic_error = dmr.reporting_statistic(samples, statistic), None
    except ValueError as error:
        statistic_value, statistic_error = None, str(error)

    st.subheader("Results")
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Samples", stats["count"])
    c2.metric(method, "n/a" if method_result is None else f"{method_result:.3f} {unit}")
    c3.metric(statistic, "n/a" if statistic_value is None else f"{statistic_value:.3f} {unit}")
    c4.metric("Highest result", f"{stats['maximum']:.3f} {unit}")
    for message in filter(None, (method_error, statistic_error)):
        st.warning(message)
    if method.startswith(("Flow", "Duration")) and method_result is not None:
        st.caption("Flow weighting assumes each flow is representative of its sample and that sampling "
                   "intervals neither overlap nor leave gaps.")

    comparisons = []
    if avg_limit is not None and method_result is not None:
        comparisons.append({"Comparison": f"Average ({method.lower()})", "Value": method_result,
                            "Limit": avg_limit, "Outcome": dmr.compare_to_limit(method_result, avg_limit)})
    if max_limit is not None:
        comparisons.append({"Comparison": "Highest individual result", "Value": stats["maximum"],
                            "Limit": max_limit, "Outcome": dmr.compare_to_limit(stats["maximum"], max_limit)})
    if comparisons:
        st.markdown("**Comparison with entered limits**")
        for comparison in comparisons:
            margin = comparison["Limit"] - comparison["Value"]
            text = (f"{comparison['Comparison']}: {comparison['Value']:.3f} vs. limit {comparison['Limit']:.3f} "
                    f"{unit} ({margin:+.3f}). **{comparison['Outcome']}.**")
            (st.success if comparison["Outcome"] == "At or below limit" else st.error)(text)
        st.caption("A permit's daily maximum may be defined on a daily composite rather than an individual "
                   "sample. Confirm the permit's definitions before reporting.")

    with st.expander("Daily statistics"):
        daily_rows = [{"Date": day, "Samples": v["count"], f"Average ({unit})": round(v["average"], 3),
                       f"Maximum ({unit})": round(v["maximum"], 3), f"Minimum ({unit})": round(v["minimum"], 3)}
                      for day, v in daily.items()]
        st.dataframe(daily_rows, hide_index=True)

    _mass_loading(method_result if method_result is not None else stats["average"], unit, samples, flow_unit)

    facility_info = {"Facility": facility, "Permit number": permit, "Outfall": outfall, "Reporting contact": contact,
                     "Reporting period": f"{period_start.isoformat()} to {period_end.isoformat()}"}
    export_rows = [{**facility_info, "Parameter": parameter, "Unit": unit,
                    "Sample date": s.sample_date.isoformat(), "Result": s.result, "Flow": s.flow,
                    "Flow unit": flow_unit, "Duration (hours)": s.duration_hours, "Qualifier": s.qualifier,
                    "Detection limit": s.detection_limit, "Reporting limit": s.reporting_limit} for s in samples]
    c1, c2 = st.columns(2)
    c1.download_button("Download monitoring data (CSV)", to_csv(export_rows), "waterbid_monitoring_data.csv",
                       "text/csv")
    c2.download_button(
        "Download summary report (PDF)",
        reports.dmr_report(facility=facility_info, parameter=parameter, unit=unit, flow_unit=flow_unit,
                           samples=samples, statistics=stats, daily=daily, method=method,
                           method_result=method_result, method_error=method_error, comparisons=comparisons),
        "waterbid_dmr_summary.pdf", "application/pdf", type="primary",
    )


def _mass_loading(concentration: float, unit: str, samples, flow_unit: str) -> None:
    with st.expander("Mass loading (lb/day)"):
        if unit not in ("mg/L", "µg/L"):
            st.caption("Mass loading needs a concentration in mg/L or µg/L.")
            return
        flows = [s.flow for s in samples if s.flow is not None]
        c1, c2 = st.columns(2)
        conc = c1.number_input(f"Concentration ({unit})", 0.0, value=float(round(concentration, 3)), format="%.3f")
        flow = c2.number_input(f"Flow ({flow_unit})", 0.0, value=float(round(sum(flows) / len(flows), 3)) if flows
                               else 1.0, format="%.3f")
        load = dmr.mass_loading(conc, unit, flow, flow_unit)
        st.metric("Loading", f"{load:,.2f} lb/day")
        st.caption("Loading = 8.34 × concentration (mg/L) × flow (MGD). Inputs are converted to those units first.")
