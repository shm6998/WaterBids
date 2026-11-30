"""Preliminary SPCC (40 CFR Part 112) applicability screening.

This encodes the federal capacity thresholds and common exclusions. It is a
screening aid, not an applicability determination or an SPCC plan.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from waterbid.validation import parse_number

ABOVEGROUND = "Aboveground / partially buried / vaulted"
BURIED = "Completely buried"
LOCATIONS = (ABOVEGROUND, BURIED)

NO_EXCLUSION = "None / not verified"
UNDER_55 = "Under 55 gallons"
PERMANENTLY_CLOSED = "Permanently closed (verified)"
MOTIVE_POWER = "Motive power container (verified)"
WASTEWATER = "Exclusively wastewater treatment (verified)"
OTHER_EXCLUSION = "Other exclusion — review"
COMPLIANT_UST = "Part 280/281 compliant completely buried UST (verified)"
EXCLUSIONS = (NO_EXCLUSION, UNDER_55, PERMANENTLY_CLOSED, MOTIVE_POWER, WASTEWATER, OTHER_EXCLUSION, COMPLIANT_UST)

MIN_CONTAINER_GALLONS = 55
ABOVEGROUND_THRESHOLD = 1_320      # applies when aggregate capacity is GREATER than this
BURIED_THRESHOLD = 42_000
QUALIFIED_AGGREGATE_LIMIT = 10_000
TIER_I_CONTAINER_LIMIT = 5_000

ANSWERS = ("Unsure", "Yes", "No")


@dataclass
class Inventory:
    aboveground: float = 0.0
    buried: float = 0.0
    largest_aboveground: float = 0.0
    ledger: list[dict] = field(default_factory=list)
    flags: list[str] = field(default_factory=list)

    @property
    def exceeds_threshold(self) -> bool:
        return self.aboveground > ABOVEGROUND_THRESHOLD or self.buried > BURIED_THRESHOLD


@dataclass(frozen=True)
class Finding:
    level: str      # "review", "not_indicated", "likely", "below"
    headline: str
    detail: str


def evaluate_inventory(rows: list[dict]) -> Inventory:
    """Total countable capacity, recording why each container is or is not counted."""
    inventory = Inventory()
    for number, row in enumerate(rows, start=1):
        if not any(str(v or "").strip() for v in row.values()):
            continue
        try:
            name = str(row.get("Container") or "").strip()
            capacity = parse_number(row.get("Capacity (gal)"), field="Capacity", minimum=0, exclusive_minimum=True)
            quantity = parse_number(row.get("Quantity"), field="Quantity", minimum=1)
            location = row.get("Location")
            exclusion = row.get("Exclusion")
            if not name or not float(quantity).is_integer() or location not in LOCATIONS or exclusion not in EXCLUSIONS:
                raise ValueError
        except (ValueError, TypeError):
            inventory.flags.append(f"Row {number}: incomplete or invalid container data")
            continue

        total = capacity * int(quantity)
        counted, treatment = True, "Counted"
        if capacity < MIN_CONTAINER_GALLONS:
            counted, treatment = False, "Below 55 gallons"
        elif exclusion in (PERMANENTLY_CLOSED, MOTIVE_POWER, WASTEWATER):
            counted, treatment = False, exclusion
        elif exclusion == COMPLIANT_UST:
            if location == BURIED:
                counted, treatment = False, exclusion
            else:
                inventory.flags.append(f"{name}: compliant-UST exclusion selected for a container that is not completely buried")
        elif exclusion == OTHER_EXCLUSION:
            inventory.flags.append(f"{name}: claimed exclusion needs review; capacity counted provisionally")
        elif exclusion == UNDER_55:
            inventory.flags.append(f"{name}: marked under 55 gallons but capacity is {capacity:,.0f} gallons")

        if counted:
            if location == BURIED:
                inventory.buried += total
            else:
                inventory.aboveground += total
                inventory.largest_aboveground = max(inventory.largest_aboveground, capacity)

        inventory.ledger.append({
            "Container": name, "Location": location, "Total capacity (gal)": total,
            "Counted (gal)": total if counted else 0.0, "Treatment": treatment,
        })
    return inventory


def applicability(inventory: Inventory, non_transportation: str, handles_oil: str, discharge: str) -> Finding:
    answers = (non_transportation, handles_oil, discharge)
    if any(answer not in ANSWERS for answer in answers):
        raise ValueError("Each facility condition must be Yes, No, or Unsure.")
    if inventory.flags:
        return Finding("review", "Further review required",
                       "The inventory has inconsistencies or unresolved exclusions.")
    if "Unsure" in answers:
        return Finding("review", "Further review required", "At least one facility condition is uncertain.")
    if "No" in answers:
        return Finding("not_indicated", "SPCC not indicated by the conditions entered",
                       "Confirm the answers, including mixed-use operations and drainage pathways.")
    if inventory.exceeds_threshold:
        return Finding("likely", "SPCC likely applies",
                       "Assuming the inventory and exclusion claims are accurate.")
    return Finding("below", "Capacity threshold not exceeded",
                   "Verify that the inventory is complete and the exclusions are valid.")


def qualified_facility(inventory: Inventory, spill_history: str) -> Finding:
    """Preliminary Tier I / Tier II qualified-facility pathway (40 CFR 112.3(g))."""
    if inventory.buried > 0:
        return Finding("review", "Further review required",
                       "Completely buried storage is present; assess the pathway separately.")
    if inventory.aboveground > QUALIFIED_AGGREGATE_LIMIT:
        return Finding("not_indicated", "Not eligible for Tier I or Tier II",
                       "Aggregate aboveground capacity exceeds 10,000 gallons.")
    if spill_history == "Unsure":
        return Finding("review", "Further review required", "Confirm the facility's discharge history first.")
    if spill_history == "Yes":
        return Finding("not_indicated", "Not eligible for Tier I or Tier II",
                       "The reported discharge history does not meet the criteria.")
    if spill_history != "No":
        raise ValueError("Discharge history must be Yes, No, or Unsure.")
    if inventory.largest_aboveground > TIER_I_CONTAINER_LIMIT:
        return Finding("likely", "Potential Tier II qualified facility",
                       "At least one aboveground container exceeds 5,000 gallons.")
    return Finding("likely", "Potential Tier I qualified facility",
                   "No aboveground container exceeds 5,000 gallons.")
