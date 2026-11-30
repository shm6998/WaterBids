from datetime import date

from waterbid import dmr, reports, spcc


def test_spcc_report_handles_markup_characters():
    inventory = spcc.evaluate_inventory([{"Container": "Tank <A> & B", "Location": spcc.ABOVEGROUND,
                                          "Capacity (gal)": 2000, "Quantity": 1, "Exclusion": spcc.NO_EXCLUSION}])
    finding = spcc.applicability(inventory, "Yes", "Yes", "Yes")
    pdf = reports.spcc_report(facility="Smith & Sons <Plant>", state="NY",
                              answers={"Handles oil": "Yes"}, inventory=inventory, finding=finding,
                              qualified=spcc.qualified_facility(inventory, "No"), spill_history="No")
    assert pdf.startswith(b"%PDF")


def test_dmr_report_builds_with_missing_method_result():
    samples = [dmr.Sample(date(2026, 11, 1), 10.0), dmr.Sample(date(2026, 11, 2), 20.0, flow=1.5)]
    pdf = reports.dmr_report(
        facility={"Facility": "A & B Treatment", "Permit": "NY0000000"},
        parameter="BOD5", unit="mg/L", flow_unit="MGD", samples=samples,
        statistics=dmr.summary_statistics([s.result for s in samples]),
        daily=dmr.daily_statistics(samples), method="Flow-weighted average", method_result=None,
        method_error="missing flow", comparisons=[{"Comparison": "Average", "Value": 15.0, "Limit": 30.0,
                                                   "Outcome": "At or below limit"}],
    )
    assert pdf.startswith(b"%PDF")
