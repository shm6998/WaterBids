"""Public water systems and violations from EPA SDWIS via Envirofacts (no key)."""

from __future__ import annotations

from urllib.parse import quote

from waterbid.http import SourceError, get_json
from waterbid.validation import clean_text, normalize_pwsid, normalize_state, parse_date

SOURCE = "EPA SDWIS"
BASE_URL = "https://data.epa.gov/efservice"
MAX_ROWS = 500

SYSTEM_TYPES = {
    "CWS": "Community water system",
    "NTNCWS": "Non-transient non-community",
    "TNCWS": "Transient non-community",
}
SOURCE_TYPES = {"GW": "Groundwater", "SW": "Surface water", "GU": "Groundwater under influence",
                "GWP": "Purchased groundwater", "SWP": "Purchased surface water", "GUP": "Purchased GUDI"}
OWNER_TYPES = {"F": "Federal", "L": "Local government", "M": "Public/private", "N": "Native American",
               "P": "Private", "S": "State"}
VIOLATION_CATEGORIES = {
    "MCL": "Maximum contaminant level", "MRDL": "Maximum residual disinfectant level",
    "TT": "Treatment technique", "MR": "Monitoring and reporting", "MON": "Monitoring",
    "RPT": "Reporting", "Other": "Other",
}


def search_systems(state: str, name: str = "", city: str = "", min_population: int = 0,
                   system_type: str = "", rows: int = 100) -> list[dict]:
    """Active public water systems in a state, optionally filtered."""
    state_code = normalize_state(state)
    if state_code is None:
        raise ValueError("Choose a valid two-letter state code.")
    if not 1 <= rows <= MAX_ROWS:
        raise ValueError(f"Rows must be between 1 and {MAX_ROWS}.")
    if min_population < 0:
        raise ValueError("Minimum population cannot be negative.")
    if system_type and system_type not in SYSTEM_TYPES:
        raise ValueError(f"Unknown system type {system_type!r}.")

    path = ["WATER_SYSTEM", "PRIMACY_AGENCY_CODE", state_code, "PWS_ACTIVITY_CODE", "A"]
    if name.strip():
        path += ["PWS_NAME", "CONTAINING", _segment(name)]
    if city.strip():
        path += ["CITY_NAME", "CONTAINING", _segment(city)]
    if system_type:
        path += ["PWS_TYPE_CODE", system_type]
    if min_population:
        path += ["POPULATION_SERVED_COUNT", ">", str(int(min_population) - 1)]
    path += ["ROWS", f"0:{rows - 1}", "JSON"]

    payload = get_json(SOURCE, f"{BASE_URL}/{'/'.join(path)}", timeout=90)
    if not isinstance(payload, list):
        raise SourceError(SOURCE, "unexpected response format.")
    systems = [_system_row(raw) for raw in payload if isinstance(raw, dict)]
    systems = [row for row in systems if row]
    return sorted(systems, key=lambda row: -(row["Population served"] or 0))


def violations(pwsid: str, rows: int = 200) -> list[dict]:
    """Violation history for one water system, newest first."""
    system_id = normalize_pwsid(pwsid)
    if system_id is None:
        raise ValueError(f"{pwsid!r} is not a valid water system ID (e.g. NY0100189).")
    payload = get_json(SOURCE, f"{BASE_URL}/VIOLATION/PWSID/{system_id}/ROWS/0:{rows - 1}/JSON", timeout=90)
    if not isinstance(payload, list):
        raise SourceError(SOURCE, "unexpected response format.")
    records = []
    seen = set()
    for raw in payload:
        if not isinstance(raw, dict):
            continue
        violation_id = str(raw.get("violation_id") or "")
        if violation_id in seen:
            continue
        seen.add(violation_id)
        begin = parse_date(raw.get("compl_per_begin_date"))
        returned = parse_date(raw.get("rtc_date"))
        category = str(raw.get("violation_category_code") or "")
        records.append({
            "Violation ID": violation_id,
            "Period begins": begin.isoformat() if begin else "",
            "Category": VIOLATION_CATEGORIES.get(category, category or "Unknown"),
            "Health-based": raw.get("is_health_based_ind") == "Y",
            "Violation code": str(raw.get("violation_code") or ""),
            "Contaminant code": str(raw.get("contaminant_code") or ""),
            "Rule code": str(raw.get("rule_code") or ""),
            "Returned to compliance": returned.isoformat() if returned else "Not recorded",
            "Public notice tier": raw.get("public_notification_tier"),
        })
    return sorted(records, key=lambda row: row["Period begins"], reverse=True)


def _system_row(raw: dict) -> dict | None:
    pwsid = normalize_pwsid(raw.get("pwsid"))
    if pwsid is None:
        return None
    population = raw.get("population_served_count")
    population = int(population) if isinstance(population, (int, float)) and population >= 0 else None
    return {
        "PWSID": pwsid,
        "Name": clean_text(raw.get("pws_name")).title(),
        "City": clean_text(raw.get("city_name")).title(),
        "State": clean_text(raw.get("state_code")),
        "Type": SYSTEM_TYPES.get(raw.get("pws_type_code"), raw.get("pws_type_code") or ""),
        "Water source": SOURCE_TYPES.get(raw.get("primary_source_code"), raw.get("primary_source_code") or ""),
        "Owner": OWNER_TYPES.get(raw.get("owner_type_code"), raw.get("owner_type_code") or ""),
        "Population served": population,
        "Service connections": raw.get("service_connections_count"),
    }


def _segment(value: str) -> str:
    text = clean_text(value).upper()
    if len(text) < 2:
        raise ValueError("Search text must be at least two characters.")
    return quote(text, safe="")
