"""Discharge Monitoring Report calculations.

All results are preliminary mathematical summaries. The governing permit
defines which statistic, averaging method, rounding, and nondetect handling
actually apply.
"""

from __future__ import annotations

import math
from collections import OrderedDict
from dataclasses import dataclass
from datetime import date
from statistics import mean

from waterbid.validation import parse_date, parse_number

AVERAGING_METHODS = (
    "Arithmetic mean of samples",
    "Mean of daily averages",
    "Flow-weighted average",
    "Duration-adjusted flow-weighted average",
)
REPORTING_STATISTICS = ("Monthly average", "Instantaneous maximum", "Instantaneous minimum",
                        "Daily maximum", "Daily minimum")
QUALIFIERS = ("Detected", "Not detected (ND)", "Below detection limit")
CONCENTRATION_UNITS = ("mg/L", "µg/L", "lb/day", "Other")
FLOW_UNITS = ("MGD", "GPM", "CFS")

# Conversion factors to million gallons per day.
FLOW_TO_MGD = {"MGD": 1.0, "GPM": 1440 / 1_000_000, "CFS": 0.646317}
# Pounds per gallon of water times (mg/L -> lb/gal scaling): the standard 8.34 factor.
LOADING_FACTOR = 8.34


@dataclass(frozen=True)
class Sample:
    sample_date: date
    result: float
    flow: float | None = None
    duration_hours: float | None = None
    qualifier: str = "Detected"
    detection_limit: float | None = None
    reporting_limit: float | None = None


def month_bounds(any_day: date) -> tuple[date, date]:
    """First and last day of the month containing ``any_day``."""
    first = any_day.replace(day=1)
    following = date(first.year + (first.month == 12), first.month % 12 + 1, 1)
    return first, date.fromordinal(following.toordinal() - 1)


def validate_samples(rows: list[dict], period_start: date, period_end: date) -> list[Sample]:
    """Validate editor rows and return typed samples.

    Collects every problem before failing so the user can fix them in one pass.
    Rows that are completely blank (a common artifact of the table editor) are
    ignored.
    """
    samples: list[Sample] = []
    errors: list[str] = []

    for number, row in enumerate(rows, start=1):
        if all(_blank(v) for v in row.values()):
            continue
        label = f"Sample {number}"

        sample_date = parse_date(row.get("Sample Date"))
        if sample_date is None:
            errors.append(f"{label}: a valid sample date is required.")
        elif not period_start <= sample_date <= period_end:
            errors.append(f"{label}: {sample_date} is outside the reporting period.")

        values = {}
        for key, field_name, kwargs in (
            ("Result", "result", {"allow_none": str(row.get("Qualifier") or "") != "Detected"}),
            ("Flow", "flow", {"allow_none": True, "minimum": 0, "exclusive_minimum": True}),
            ("Duration (hours)", "duration", {"allow_none": True, "minimum": 0, "exclusive_minimum": True}),
            ("DL", "detection limit", {"allow_none": True, "minimum": 0}),
            ("RL", "reporting limit", {"allow_none": True, "minimum": 0}),
        ):
            try:
                values[key] = parse_number(row.get(key), field=field_name, **kwargs)
            except ValueError as error:
                errors.append(f"{label}: {error}")
                values[key] = None

        if values.get("Duration (hours)") is not None and values["Duration (hours)"] > 24 * 31:
            errors.append(f"{label}: duration cannot exceed the length of a month.")
        if values.get("DL") is not None and values.get("RL") is not None and values["DL"] > values["RL"]:
            errors.append(f"{label}: detection limit exceeds reporting limit.")

        qualifier = str(row.get("Qualifier") or "").strip()
        if qualifier not in QUALIFIERS:
            errors.append(f"{label}: choose a result qualifier.")
        elif qualifier != "Detected":
            errors.append(
                f"{label}: '{qualifier}' results need permit-specific handling. "
                "WaterBid does not substitute zero or the detection limit."
            )

        if sample_date is not None and values.get("Result") is not None and qualifier == "Detected":
            samples.append(Sample(sample_date, values["Result"], values["Flow"], values["Duration (hours)"],
                                  qualifier, values["DL"], values["RL"]))

    if errors:
        raise ValueError("\n".join(errors))
    if not samples:
        raise ValueError("Enter at least one monitoring result.")
    return samples


CSV_COLUMNS = {
    "Sample Date": ("sample date", "date", "sampled", "collection date", "sample_date"),
    "Result": ("result", "value", "concentration", "measurement"),
    "Flow": ("flow", "flow rate"),
    "Duration (hours)": ("duration (hours)", "duration", "hours", "duration_hours"),
    "Qualifier": ("qualifier", "result qualifier", "flag"),
    "DL": ("dl", "detection limit", "mdl"),
    "RL": ("rl", "reporting limit", "mrl", "pql"),
}
MAX_CSV_ROWS = 1000
MAX_CSV_BYTES = 1_000_000
CSV_TEMPLATE = ("Sample Date,Result,Flow,Duration (hours),Qualifier,DL,RL\n"
                "2026-11-03,12.5,1.8,24,Detected,0.5,2\n"
                "2026-11-10,<2,1.6,24,,,2\n"
                "2026-11-17,ND,1.7,24,,0.5,2\n")


def samples_from_csv(data: bytes) -> list[dict]:
    """Read lab results from CSV into rows for the sample editor.

    Headers are matched case-insensitively against common lab-report names.
    ``ND`` or ``<value`` results are recorded with a nondetect qualifier, so
    they are flagged for permit-specific handling rather than guessed at.
    """
    import csv
    import io

    if len(data) > MAX_CSV_BYTES:
        raise ValueError("The file is larger than 1 MB. Split it into monthly files.")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    reader = csv.DictReader(io.StringIO(text))
    headers = {h.strip().casefold(): h for h in (reader.fieldnames or []) if h}
    mapping = {}
    for column, aliases in CSV_COLUMNS.items():
        found = next((headers[a] for a in (column.casefold(), *aliases) if a in headers), None)
        if found:
            mapping[column] = found
    missing = [c for c in ("Sample Date", "Result") if c not in mapping]
    if missing:
        raise ValueError(f"The file needs {' and '.join(missing)} columns. Download the template for the expected layout.")

    rows = []
    for number, raw in enumerate(reader, start=2):
        if number - 1 > MAX_CSV_ROWS:
            raise ValueError(f"The file has more than {MAX_CSV_ROWS:,} rows.")
        values = {column: str(raw.get(source) or "").strip() for column, source in mapping.items()}
        if not any(values.values()):
            continue
        result_text = values.get("Result", "")
        qualifier = values.get("Qualifier") or "Detected"
        result: object = result_text
        if result_text.upper() in ("ND", "NOT DETECTED", "U"):
            qualifier, result = "Not detected (ND)", None
        elif result_text.startswith("<"):
            qualifier, result = "Below detection limit", result_text.lstrip("<").strip()
        if qualifier not in QUALIFIERS:
            qualifier = {"nd": "Not detected (ND)", "u": "Not detected (ND)", "<": "Below detection limit"}.get(
                qualifier.casefold(), "Detected")
        rows.append({
            "Sample Date": parse_date(values.get("Sample Date")),
            "Result": _number_or_none(result),
            "Flow": _number_or_none(values.get("Flow")),
            "Duration (hours)": _number_or_none(values.get("Duration (hours)")),
            "Qualifier": qualifier,
            "DL": _number_or_none(values.get("DL")),
            "RL": _number_or_none(values.get("RL")),
        })
    if not rows:
        raise ValueError("The file has no sample rows.")
    return rows


def _number_or_none(value: object) -> float | None:
    try:
        return parse_number(str(value).replace(",", ""), allow_none=True) if value not in (None, "") else None
    except ValueError:
        return None


def summary_statistics(values: list[float]) -> dict:
    numbers = [_finite(v, "Result") for v in values]
    if not numbers:
        return {"count": 0, "average": None, "maximum": None, "minimum": None}
    return {"count": len(numbers), "average": mean(numbers), "maximum": max(numbers), "minimum": min(numbers)}


def daily_statistics(samples: list[Sample]) -> OrderedDict[str, dict]:
    grouped: dict[date, list[float]] = {}
    for sample in samples:
        grouped.setdefault(sample.sample_date, []).append(sample.result)
    return OrderedDict(
        (day.isoformat(), summary_statistics(values)) for day, values in sorted(grouped.items())
    )


def calculate_average(samples: list[Sample], method: str) -> float:
    if not samples:
        raise ValueError("At least one sample is required.")
    values = [s.result for s in samples]

    if method == "Arithmetic mean of samples":
        return mean(values)
    if method == "Mean of daily averages":
        return mean(day["average"] for day in daily_statistics(samples).values())
    if method == "Flow-weighted average":
        flows = _required(samples, "flow", "Flow-weighted averaging")
        return sum(c * q for c, q in zip(values, flows, strict=True)) / sum(flows)
    if method == "Duration-adjusted flow-weighted average":
        flows = _required(samples, "flow", "Duration-adjusted averaging")
        hours = _required(samples, "duration_hours", "Duration-adjusted averaging")
        volumes = [q * t for q, t in zip(flows, hours, strict=True)]
        total = sum(volumes)
        if not math.isfinite(total) or total <= 0:
            raise ValueError("Total flow volume must be positive.")
        return sum(c * v for c, v in zip(values, volumes, strict=True)) / total
    raise ValueError(f"Unsupported averaging method: {method}")


def reporting_statistic(samples: list[Sample], statistic: str) -> float:
    if statistic in ("Daily maximum", "Daily minimum"):
        raise ValueError(
            f"{statistic} depends on the permit's daily aggregation rule (for example, "
            "a composite versus grab samples), which WaterBid does not assume."
        )
    stats = summary_statistics([s.result for s in samples])
    key = {"Monthly average": "average", "Instantaneous maximum": "maximum",
           "Instantaneous minimum": "minimum"}.get(statistic)
    if key is None:
        raise ValueError(f"Unsupported reporting statistic: {statistic}")
    return stats[key]


def compare_to_limit(value: float, limit: float) -> str:
    return "At or below limit" if value <= limit else "Exceeds limit"


def flow_to_mgd(flow: float, unit: str) -> float:
    if unit not in FLOW_TO_MGD:
        raise ValueError(f"Unsupported flow unit: {unit}")
    return _finite(flow, "Flow") * FLOW_TO_MGD[unit]


def mass_loading(concentration: float, concentration_unit: str, flow: float, flow_unit: str) -> float:
    """Pollutant load in lb/day: 8.34 × C (mg/L) × Q (MGD)."""
    c = parse_number(concentration, field="Concentration", minimum=0)
    q = parse_number(flow, field="Flow", minimum=0)
    if concentration_unit == "µg/L":
        c /= 1000
    elif concentration_unit != "mg/L":
        raise ValueError("Mass loading needs a concentration in mg/L or µg/L.")
    return LOADING_FACTOR * c * flow_to_mgd(q, flow_unit)


def _required(samples: list[Sample], attribute: str, purpose: str) -> list[float]:
    missing = [str(i) for i, s in enumerate(samples, start=1) if getattr(s, attribute) is None]
    if missing:
        name = "flow" if attribute == "flow" else "sampling duration"
        raise ValueError(f"{purpose} needs a {name} for every sample (missing: sample {', '.join(missing)}).")
    return [getattr(s, attribute) for s in samples]


def _finite(value: object, field: str) -> float:
    return parse_number(value, field=field)


def _blank(value: object) -> bool:
    return value is None or (isinstance(value, str) and not value.strip()) or (
        isinstance(value, float) and math.isnan(value))
