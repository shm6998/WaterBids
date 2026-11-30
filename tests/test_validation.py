from datetime import date

import pytest

from waterbid.validation import (
    clean_text,
    normalize_naics,
    normalize_npdes_id,
    normalize_pwsid,
    normalize_state,
    parse_date,
    parse_datetime,
    parse_number,
    safe_url,
)


def test_clean_text_strips_html_entities_and_control_characters():
    raw = "<p>The City\x1as online portal &amp; (\x1aRFx)</p>\n\n  next"
    assert clean_text(raw) == "The City's online portal & (RFx) next"


def test_clean_text_truncates_with_ellipsis():
    assert clean_text("abcdefghij", max_length=5) == "abcd…"


@pytest.mark.parametrize("value, expected", [
    ("2026-11-18T16:00:00.000", date(2026, 11, 18)),
    ("2026-11-18", date(2026, 11, 18)),
    ("12/31/2026", date(2026, 12, 31)),
    ("31-JAN-25", date(2025, 1, 31)),
    ("2026-12-15T14:00:00-05:00", date(2026, 12, 15)),
    ("2024-12-19 00:00:00", date(2024, 12, 19)),
    ("not a date", None),
    ("", None),
    (None, None),
])
def test_parse_date_handles_every_source_format(value, expected):
    assert parse_date(value) == expected


def test_parse_datetime_accepts_trailing_z():
    assert parse_datetime("2026-11-11T16:15:04Z").tzinfo is not None


@pytest.mark.parametrize("value", [float("nan"), float("inf"), "abc", True])
def test_parse_number_rejects_non_finite_and_non_numeric(value):
    with pytest.raises(ValueError):
        parse_number(value, field="Flow")


def test_parse_number_bounds_and_optional():
    assert parse_number(None, allow_none=True) is None
    assert parse_number("2.5", minimum=0) == 2.5
    with pytest.raises(ValueError, match="greater than 0"):
        parse_number(0, minimum=0, exclusive_minimum=True)
    with pytest.raises(ValueError, match="cannot be less than 0"):
        parse_number(-1, minimum=0)


def test_identifier_normalizers():
    assert normalize_npdes_id(" ny0026191 ") == "NY0026191"
    assert normalize_npdes_id("NYR00B428") == "NYR00B428"
    assert normalize_npdes_id("NY12") is None
    assert normalize_pwsid("ny0100189") == "NY0100189"
    assert normalize_pwsid("NY01001A9") is None
    assert normalize_state("ny") == "NY"
    assert normalize_state("ZZ") is None
    assert normalize_naics("221320") == "221320"
    assert normalize_naics("22132X") is None


def test_safe_url_blocks_non_http_schemes():
    assert safe_url("https://sam.gov/opp/1/view") == "https://sam.gov/opp/1/view"
    assert safe_url("javascript:alert(1)") is None
