import pytest

from waterbid.spcc import (
    ABOVEGROUND,
    BURIED,
    COMPLIANT_UST,
    NO_EXCLUSION,
    OTHER_EXCLUSION,
    PERMANENTLY_CLOSED,
    UNDER_55,
    applicability,
    evaluate_inventory,
    qualified_facility,
)


def container(name, capacity, quantity=1, location=ABOVEGROUND, exclusion=NO_EXCLUSION):
    return {"Container": name, "Location": location, "Capacity (gal)": capacity,
            "Quantity": quantity, "Exclusion": exclusion}


@pytest.mark.parametrize("capacity, exceeds", [(1319, False), (1320, False), (1321, True)])
def test_aboveground_threshold_is_strictly_greater_than_1320(capacity, exceeds):
    inventory = evaluate_inventory([container("Tank", capacity)])
    assert inventory.exceeds_threshold is exceeds


@pytest.mark.parametrize("capacity, counted", [(5, 0), (30, 0), (54, 0), (55, 55), (275, 275)])
def test_containers_under_55_gallons_are_not_counted(capacity, counted):
    inventory = evaluate_inventory([container("Drum", capacity)])
    assert inventory.aboveground == counted


def test_buried_threshold_is_42000():
    assert not evaluate_inventory([container("UST", 42000, location=BURIED)]).exceeds_threshold
    assert evaluate_inventory([container("UST", 42001, location=BURIED)]).exceeds_threshold


def test_overview_worked_example():
    inventory = evaluate_inventory([
        container("Drums", 55, 10),
        container("Totes", 275, 2),
        container("Tank", 500),
        container("Small containers", 30, 4),
    ])
    assert inventory.aboveground == 1600
    assert inventory.buried == 0
    assert inventory.exceeds_threshold
    assert applicability(inventory, "Yes", "Yes", "Unsure").level == "review"
    assert applicability(inventory, "Yes", "Yes", "Yes").level == "likely"


def test_verified_exclusions_remove_capacity():
    inventory = evaluate_inventory([
        container("Closed tank", 2000, exclusion=PERMANENTLY_CLOSED),
        container("UST", 50000, location=BURIED, exclusion=COMPLIANT_UST),
    ])
    assert inventory.aboveground == 0 and inventory.buried == 0
    assert not inventory.flags


def test_inconsistent_exclusions_are_flagged_and_still_counted():
    inventory = evaluate_inventory([
        container("Big drum", 100, exclusion=UNDER_55),
        container("Generator", 300, exclusion=OTHER_EXCLUSION),
        container("Above UST", 1000, exclusion=COMPLIANT_UST),
    ])
    assert inventory.aboveground == 1400
    assert len(inventory.flags) == 3
    assert applicability(inventory, "Yes", "Yes", "Yes").level == "review"


@pytest.mark.parametrize("row", [
    container("", 100),
    container("Tank", 0),
    container("Tank", 100, quantity=1.5),
    container("Tank", "abc"),
    container("Tank", 100, location="Floating"),
])
def test_invalid_rows_are_flagged_not_counted(row):
    inventory = evaluate_inventory([row])
    assert inventory.aboveground == 0
    assert inventory.flags


def test_blank_editor_rows_are_ignored():
    assert evaluate_inventory([{"Container": None, "Capacity (gal)": None}]).flags == []


def test_any_no_answer_means_not_indicated():
    inventory = evaluate_inventory([container("Tank", 5000)])
    assert applicability(inventory, "Yes", "No", "Yes").level == "not_indicated"


def test_qualified_facility_tiers():
    tier_one = evaluate_inventory([container("Tank", 5000), container("Tank 2", 4000)])
    assert qualified_facility(tier_one, "No").headline.startswith("Potential Tier I ")
    tier_two = evaluate_inventory([container("Tank", 6000)])
    assert "Tier II" in qualified_facility(tier_two, "No").headline
    too_big = evaluate_inventory([container("Tank", 6000, 2)])
    assert qualified_facility(too_big, "No").level == "not_indicated"
    assert qualified_facility(tier_one, "Yes").level == "not_indicated"
    assert qualified_facility(tier_one, "Unsure").level == "review"
    buried = evaluate_inventory([container("Tank", 2000), container("UST", 1000, location=BURIED)])
    assert qualified_facility(buried, "No").level == "review"
