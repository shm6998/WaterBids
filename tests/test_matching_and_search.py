from datetime import date

import pytest

from tests.conftest import nyc_raw, sam_raw
from waterbid import matching
from waterbid.search import SearchCriteria, deadline_status, run_search
from waterbid.sources import GRANTS, NYC, SAM

TODAY = date(2026, 11, 10)


def test_whole_word_matching_avoids_substring_hits():
    assert matching.score_opportunity("Collaboration software licenses", "",
                                      topic="Laboratory / testing") is None


def test_title_context_scores_high():
    match = matching.score_opportunity("Wastewater treatment plant upgrade", "Sewer and sludge handling")
    assert match.relevance == "High"
    assert "Title: wastewater" in match.reasons


def test_unrelated_service_penalty():
    match = matching.score_opportunity("Fire alarm monitoring", "Environmental monitoring of alarm panels")
    assert match is None


def test_broad_naics_alone_is_a_weak_signal():
    match = matching.score_opportunity("Building renovation", "", "237990", topic="Infrastructure")
    assert match.relevance == "Low" and match.score == 1


def test_keyword_must_appear():
    assert matching.score_opportunity("Wastewater upgrade", "", keyword="PFAS") is None
    assert matching.score_opportunity("Wastewater PFAS study", "", keyword="pfas") is not None


def test_meets_minimum():
    low = matching.Match("Low", 1, "")
    assert matching.meets_minimum(low, "All potential matches")
    assert not matching.meets_minimum(low, "Medium or higher")


@pytest.mark.parametrize("due, status, days", [
    ("2026-11-09", "Closed", -1),
    ("2026-11-10", "Due today", 0),
    ("2026-11-17", "Due within 7 days", 7),
    ("2026-11-18", "Open", 8),
    ("", "Not listed", None),
])
def test_deadline_status(due, status, days):
    assert deadline_status(due, TODAY) == (status, days)


def test_search_normalizes_cleans_and_scores_nyc_records():
    result = run_search({NYC: [nyc_raw()]}, SearchCriteria(sources=(NYC,)), TODAY)
    [record] = result.records
    assert record["Source"] == "NYC City Record"
    assert record["Notice ID"] == "82627P0002"
    assert record["Description"].startswith("Design of stormwater")
    assert "<p>" not in record["Description"]
    assert record["Official link"] == "https://a856-cityrecord.nyc.gov/RequestDetail/20261014029"
    assert record["Due date"] == "2026-11-18"


def test_non_solicitations_are_excluded_and_counted():
    raws = [nyc_raw(), nyc_raw(request_id="2", pin="P2", type_of_notice_description="Award")]
    result = run_search({NYC: raws}, SearchCriteria(sources=(NYC,)), TODAY)
    assert len(result.records) == 1
    assert result.reports[0].rejected == {"Not a procurement solicitation": 1}


def test_data_quality_issues_are_flagged():
    raw = nyc_raw(due_date="TBD", agency_name="")
    result = run_search({NYC: [raw]}, SearchCriteria(sources=(NYC,), deadline_filter="Include closed"), TODAY)
    issues = result.records[0]["Data issues"]
    assert "Deadline could not be parsed" in issues
    assert "Agency not listed" in issues


def test_deadline_before_published_is_flagged():
    raw = sam_raw(postedDate="2026-11-05", responseDeadLine="2026-11-01")
    result = run_search({SAM: [raw]}, SearchCriteria(sources=(SAM,), deadline_filter="Include closed"), TODAY)
    assert "Deadline is before the published date" in result.records[0]["Data issues"]


def test_closed_deadlines_filtered_by_default():
    raw = sam_raw(responseDeadLine="2026-11-01")
    assert run_search({SAM: [raw]}, SearchCriteria(sources=(SAM,)), TODAY).records == []


def test_duplicates_keep_one_record():
    result = run_search({SAM: [sam_raw(), sam_raw()]}, SearchCriteria(sources=(SAM,)), TODAY)
    assert len(result.records) == 1


def test_sam_record_uses_direct_link_and_hides_description_url():
    result = run_search({SAM: [sam_raw()]}, SearchCriteria(sources=(SAM,)), TODAY)
    record = result.records[0]
    assert record["Official link"] == "https://sam.gov/opp/0123456789abcdef0123456789abcdef/view"
    assert not record["Description"].startswith("http")
    assert record["NAICS"] == "221320"


def test_grants_records_are_typed_as_grants():
    raw = {"id": "364019", "number": "TAT-FY27", "title": "Technical Assistance and Training Grant Program",
           "agency": "Rural Utilities Service", "openDate": "10/01/2026", "closeDate": "12/31/2026",
           "oppStatus": "posted", "cfdaList": ["10.761"],
           "matchedSearches": ["wastewater", "drinking water", "water quality"]}
    result = run_search({GRANTS: [raw]}, SearchCriteria(sources=(GRANTS,)), TODAY)
    [record] = result.records
    assert record["Type"] == "Grant"
    assert record["Relevance"] == "High"
    assert record["Due date"] == "2026-12-31"
    assert record["Official link"].endswith("/364019")


def test_invalid_criteria_rejected():
    with pytest.raises(ValueError):
        run_search({}, SearchCriteria(sources=()), TODAY)
    with pytest.raises(ValueError):
        run_search({}, SearchCriteria(topic="Nope"), TODAY)
