from datetime import date

import pytest

from waterbid.dmr import (
    Sample,
    calculate_average,
    compare_to_limit,
    daily_statistics,
    flow_to_mgd,
    mass_loading,
    month_bounds,
    reporting_statistic,
    summary_statistics,
    validate_samples,
)

START, END = date(2026, 11, 1), date(2026, 11, 30)

# Worked example from the WaterBid overview (section 11.2).
EXAMPLE = [
    Sample(date(2026, 11, 1), 10, flow=1, duration_hours=2),
    Sample(date(2026, 11, 2), 20, flow=2, duration_hours=4),
    Sample(date(2026, 11, 3), 30, flow=3, duration_hours=6),
]


def row(day=1, result=12.0, flow=None, duration=None, qualifier="Detected", dl=None, rl=None):
    return {"Sample Date": date(2026, 11, day), "Result": result, "Flow": flow, "Duration (hours)": duration,
            "Qualifier": qualifier, "DL": dl, "RL": rl}


def test_averaging_methods_match_worked_example():
    assert calculate_average(EXAMPLE, "Arithmetic mean of samples") == pytest.approx(20)
    assert calculate_average(EXAMPLE, "Flow-weighted average") == pytest.approx(23.3333, rel=1e-4)
    assert calculate_average(EXAMPLE, "Duration-adjusted flow-weighted average") == pytest.approx(25.7143, rel=1e-4)


def test_worked_example_limit_comparison():
    limit = 25
    assert compare_to_limit(calculate_average(EXAMPLE, "Flow-weighted average"), limit) == "At or below limit"
    assert compare_to_limit(calculate_average(EXAMPLE, "Duration-adjusted flow-weighted average"), limit) == "Exceeds limit"


def test_mean_of_daily_averages_weights_days_equally():
    samples = [Sample(date(2026, 11, 1), 10), Sample(date(2026, 11, 1), 30), Sample(date(2026, 11, 2), 40)]
    assert calculate_average(samples, "Mean of daily averages") == pytest.approx(30)
    assert calculate_average(samples, "Arithmetic mean of samples") == pytest.approx(80 / 3)


def test_flow_weighting_requires_every_flow():
    samples = [Sample(date(2026, 11, 1), 10, flow=1), Sample(date(2026, 11, 2), 20)]
    with pytest.raises(ValueError, match="sample 2"):
        calculate_average(samples, "Flow-weighted average")


def test_daily_statistics_group_by_date():
    samples = [Sample(date(2026, 11, 2), 5), Sample(date(2026, 11, 1), 10), Sample(date(2026, 11, 1), 20)]
    daily = daily_statistics(samples)
    assert list(daily) == ["2026-11-01", "2026-11-02"]
    assert daily["2026-11-01"] == {"count": 2, "average": 15, "maximum": 20, "minimum": 10}


def test_reporting_statistics():
    assert reporting_statistic(EXAMPLE, "Instantaneous maximum") == 30
    assert reporting_statistic(EXAMPLE, "Monthly average") == 20
    with pytest.raises(ValueError, match="aggregation rule"):
        reporting_statistic(EXAMPLE, "Daily maximum")


def test_summary_of_empty_list():
    assert summary_statistics([])["average"] is None


def test_mass_loading_formula():
    assert mass_loading(25, "mg/L", 2, "MGD") == pytest.approx(417)
    assert mass_loading(25000, "µg/L", 2, "MGD") == pytest.approx(417)
    assert flow_to_mgd(694.444, "GPM") == pytest.approx(1.0, rel=1e-4)
    with pytest.raises(ValueError):
        mass_loading(25, "lb/day", 2, "MGD")


def test_month_bounds_handles_december_and_leap_years():
    assert month_bounds(date(2026, 12, 15)) == (date(2026, 12, 1), date(2026, 12, 31))
    assert month_bounds(date(2028, 2, 3)) == (date(2028, 2, 1), date(2028, 2, 29))


def test_validate_samples_accepts_good_rows_and_skips_blank_rows():
    blank = {"Sample Date": None, "Result": None, "Flow": None, "Duration (hours)": None,
             "Qualifier": None, "DL": None, "RL": None}
    samples = validate_samples([row(1, 12.0), blank, row(3, 15.0, flow=1.2)], START, END)
    assert [s.result for s in samples] == [12.0, 15.0]


def test_validate_samples_reports_every_problem_at_once():
    rows = [
        {**row(1), "Sample Date": date(2026, 10, 31)},
        row(2, flow=-1),
        row(3, dl=5, rl=1),
        row(4, qualifier="Not detected (ND)"),
        row(5, result="abc"),
    ]
    with pytest.raises(ValueError) as error:
        validate_samples(rows, START, END)
    message = str(error.value)
    for expected in ("Sample 1", "Sample 2", "Sample 3", "Sample 4", "Sample 5"):
        assert expected in message


def test_validate_samples_requires_at_least_one_result():
    with pytest.raises(ValueError, match="at least one"):
        validate_samples([], START, END)
