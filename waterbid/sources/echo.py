"""NPDES facility compliance and DMR history from EPA ECHO (no key required)."""

from __future__ import annotations

from datetime import date

from waterbid.http import SourceError, get_json
from waterbid.validation import (
    as_dict,
    as_list,
    clean_text,
    normalize_npdes_id,
    normalize_state,
    parse_date,
    parse_number,
)

SOURCE = "EPA ECHO"
FACILITIES_URL = "https://echodata.epa.gov/echo/cwa_rest_services.get_facilities"
QID_URL = "https://echodata.epa.gov/echo/cwa_rest_services.get_qid"
EFFLUENT_URL = "https://echodata.epa.gov/echo/eff_rest_services.get_effluent_chart"
REPORT_URL = "https://echo.epa.gov/detailed-facility-report?fid={registry_id}"
MAX_ROWS = 500
MAX_EFFLUENT_DAYS = 3 * 366

# Column IDs from cwa_rest_services.metadata.
COLUMNS = "1,2,4,5,7,24,26,27,30,53,56,59,61,62,66,68,100,103,104,116,123"


def search_facilities(state: str = "", name: str = "", city: str = "", permit_id: str = "",
                      rows: int = 100) -> list[dict]:
    """Find NPDES-permitted facilities by permit ID, or by state plus name/city."""
    if not 1 <= rows <= MAX_ROWS:
        raise ValueError(f"Rows must be between 1 and {MAX_ROWS}.")
    params = {"output": "JSON", "qcolumns": COLUMNS}
    if permit_id.strip():
        npdes = normalize_npdes_id(permit_id)
        if npdes is None:
            raise ValueError(f"{permit_id!r} is not a valid NPDES permit ID (e.g. NY0026191).")
        params["p_pid"] = npdes
    else:
        state_code = normalize_state(state)
        if state_code is None:
            raise ValueError("Choose a state, or enter an NPDES permit ID.")
        if not (name.strip() or city.strip()):
            raise ValueError("Enter a facility name or city to narrow the search.")
        params["p_st"] = state_code
        if name.strip():
            params["p_fn"] = clean_text(name)
        if city.strip():
            params["p_ct"] = clean_text(city)

    summary = as_dict(as_dict(get_json(SOURCE, FACILITIES_URL, params, timeout=90)).get("Results"))
    if summary.get("Error"):
        raise SourceError(SOURCE, _error_message(summary["Error"]) or "the search failed.")
    if str(summary.get("QueryRows") or "0") == "0":
        return []
    query_id = summary.get("QueryID")
    if not query_id:
        raise SourceError(SOURCE, "unexpected response format.")

    page = as_dict(as_dict(get_json(SOURCE, QID_URL, {"output": "JSON", "qid": query_id, "qcolumns": COLUMNS},
                                    timeout=90)).get("Results"))
    facilities = page.get("Facilities")
    if not isinstance(facilities, list):
        raise SourceError(SOURCE, "unexpected response format.")
    return [_facility_row(raw) for raw in facilities[:rows] if isinstance(raw, dict)]


def effluent_history(permit_id: str, start: date, end: date) -> list[dict]:
    """Every reported DMR value for a permit, with its limit, flattened to rows."""
    npdes = normalize_npdes_id(permit_id)
    if npdes is None:
        raise ValueError(f"{permit_id!r} is not a valid NPDES permit ID (e.g. NY0026191).")
    if start > end:
        raise ValueError("The start date must be on or before the end date.")
    if (end - start).days > MAX_EFFLUENT_DAYS:
        raise ValueError("Request at most three years of DMR history at a time.")

    results = as_dict(as_dict(get_json(SOURCE, EFFLUENT_URL, {
        "output": "JSON", "p_id": npdes,
        "start_date": start.strftime("%m/%d/%Y"), "end_date": end.strftime("%m/%d/%Y"),
    }, timeout=120)).get("Results"))
    if results.get("Error"):
        raise SourceError(SOURCE, _error_message(results["Error"]) or "the request failed.")
    features = results.get("PermFeatures")
    if features is None:
        return []
    if not isinstance(features, list):
        raise SourceError(SOURCE, "unexpected response format.")

    rows = []
    for feature in filter(None, map(as_dict, features)):
        outfall = str(feature.get("PermFeatureNmbr") or "")
        for parameter in filter(None, map(as_dict, as_list(feature.get("Parameters")))):
            for report in filter(None, map(as_dict, as_list(parameter.get("DischargeMonitoringReports")))):
                rows.append(_dmr_row(outfall, parameter, report))
    rows.sort(key=lambda row: (row["Outfall"], row["Parameter"], row["Period end"]))
    return rows


def current_limits(history: list[dict]) -> list[dict]:
    """The most recent numeric limit for each outfall/parameter/statistic."""
    latest: dict[tuple, dict] = {}
    for row in history:
        if row["Limit"] is None:
            continue
        key = (row["Outfall"], row["Parameter"], row["Location"], row["Statistic"], row["Limit unit"])
        if key not in latest or row["Period end"] > latest[key]["Period end"]:
            latest[key] = row
    return [
        {"Outfall": r["Outfall"], "Parameter": r["Parameter"], "Location": r["Location"],
         "Statistic": r["Statistic"], "Limit": r["Limit"], "Unit": r["Limit unit"],
         "Limit type": r["Limit type"], "As of": r["Period end"]}
        for r in sorted(latest.values(), key=lambda r: (r["Outfall"], r["Parameter"], r["Statistic"]))
    ]


def _facility_row(raw: dict) -> dict:
    registry_id = str(raw.get("RegistryID") or "").strip()
    return {
        "Permit ID": str(raw.get("SourceID") or ""),
        "Facility": clean_text(raw.get("CWPName")),
        "City": clean_text(raw.get("CWPCity")).title(),
        "State": clean_text(raw.get("CWPState")),
        "Type": clean_text(raw.get("CWPFacilityTypeIndicator")),
        "Major": raw.get("CWPMajorMinorStatusFlag") == "M",
        "Permit status": clean_text(raw.get("CWPPermitStatusDesc")),
        "Permit expires": _iso(raw.get("CWPExpirationDate")),
        "In violation": clean_text(raw.get("CWPViolStatus")) or "Unknown",
        "Quarters in noncompliance (of 12)": _int(raw.get("CWPQtrsWithNC")),
        "Inspections (5 yr)": _int(raw.get("CWPInspectionCount")),
        "Last inspection": _iso(raw.get("CWPDateLastInspection")),
        "Formal actions (5 yr)": _int(raw.get("CWPFormalEaCnt")),
        "Penalties (5 yr)": clean_text(raw.get("CWPTotalPenalties")) or "$0",
        "NAICS": clean_text(raw.get("CWPNAICSCodes")),
        "Latitude": _float(raw.get("FacLat")),
        "Longitude": _float(raw.get("FacLong")),
        "ECHO report": REPORT_URL.format(registry_id=registry_id) if registry_id.isdigit() else "",
    }


def _dmr_row(outfall: str, parameter: dict, report: dict) -> dict:
    violations = [str(v.get("ViolationCode") or v.get("ViolationDesc") or "") for v in as_list(report.get("NPDESViolations"))
                  if isinstance(v, dict)]
    return {
        "Outfall": outfall,
        "Parameter": clean_text(parameter.get("ParameterDesc")),
        "Location": clean_text(parameter.get("MonitoringLocationDesc")),
        "Period end": _iso(report.get("MonitoringPeriodEndDate")),
        "Statistic": clean_text(report.get("StatisticalBaseDesc")),
        "Limit type": clean_text(report.get("LimitValueTypeDesc")),
        "Limit": _float(report.get("LimitValueNmbr")),
        "Limit unit": clean_text(report.get("LimitUnitDesc")),
        "Reported": _float(report.get("DMRValueNmbr")),
        "Reported unit": clean_text(report.get("DMRUnitDesc")),
        "No data reason": clean_text(report.get("NODIDesc")),
        "Exceedance %": _float(report.get("ExceedencePct")),
        "Violations": ", ".join(v for v in violations if v),
    }


def _error_message(error: object) -> str:
    return clean_text(as_dict(error).get("ErrorMessage") if isinstance(error, dict) else error)


def _iso(value: object) -> str:
    parsed = parse_date(value)
    return parsed.isoformat() if parsed else ""


def _float(value: object) -> float | None:
    try:
        return parse_number(value, allow_none=True)
    except ValueError:
        return None


def _int(value: object) -> int | None:
    number = _float(value)
    return int(number) if number is not None else None
