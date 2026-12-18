import copy
from decimal import Decimal

import pytest

from subnet_contracts.sunlight.fiscal_note_parser import (
    diff_fiscal_notes,
    normalize_fiscal_note,
)


def ny_note(**overrides):
    payload = {
        "state": "NY",
        "session": 2025,
        "bill_number": "S 1234",
        "impacts": [
            {"fiscal_year": "FY2026", "category": "revenue", "fund": "General Fund", "amount": "1,250,000.10"},
            {"fiscal_year": "2026-27", "category": "Revenues", "fund": "General Fund", "amount": 900000},
            {"fiscal_year": 2026, "category": "expenditure", "fund": "Special Revenue", "amount": "0.20"},
            {"fiscal_year": "FY 2027", "category": "cost", "amount": "$(500.05)"},
        ],
    }
    payload.update(overrides)
    return payload


def test_normalize_ny_builds_multi_year_tables():
    note = normalize_fiscal_note(ny_note())
    assert note["state"] == "NY"
    assert note["bill_number"] == "S1234"
    assert note["bill_id"] == "NY-2025-S1234"
    assert note["official_url"] == "https://www.nysenate.gov/legislation/bills/2025/S1234"
    assert note["fiscal_years"] == ["FY2026", "FY2027"]

    revenue = note["revenue"]
    assert revenue["rows"] == [
        {
            "fund": "General Fund",
            "amounts": {"FY2026": Decimal("1250000.10"), "FY2027": Decimal("900000")},
            "total": Decimal("2150000.10"),
        }
    ]
    assert revenue["by_year"] == {"FY2026": Decimal("1250000.10"), "FY2027": Decimal("900000")}
    assert revenue["total"] == Decimal("2150000.10")

    expenditure = note["expenditure"]
    assert [row["fund"] for row in expenditure["rows"]] == ["All Funds", "Special Revenue"]
    assert expenditure["rows"][0]["amounts"] == {"FY2026": Decimal(0), "FY2027": Decimal("-500.05")}
    assert expenditure["by_year"] == {"FY2026": Decimal("0.20"), "FY2027": Decimal("-500.05")}
    assert expenditure["total"] == Decimal("-499.85")

    assert note["net"]["by_year"] == {"FY2026": Decimal("1249999.90"), "FY2027": Decimal("900500.05")}
    assert note["net"]["total"] == Decimal("2150499.95")


def test_totals_are_exact_decimals():
    payload = ny_note(impacts=[
        {"fiscal_year": 2026, "category": "revenue", "amount": "0.1"},
        {"fiscal_year": 2026, "category": "revenue", "fund": "Other", "amount": "0.2"},
        {"fiscal_year": 2026, "category": "revenue", "fund": "Big", "amount": "123456789012345678901234567890.01"},
    ])
    note = normalize_fiscal_note(payload)
    assert note["revenue"]["total"] == Decimal("123456789012345678901234567890.31")
    assert all(isinstance(v, Decimal) for v in note["revenue"]["by_year"].values())


@pytest.mark.parametrize(
    "state, session, bill, bill_number, url",
    [
        ("sc", 126, "H. 3456", "H3456",
         "https://www.scstatehouse.gov/sess126_2025-2026/bills/3456.htm"),
        ("FL", "2025", "CS/HB 7", "HB7", "https://www.flsenate.gov/Session/Bill/2025/7"),
        ("WY", 2025, "HB 1", "HB0001", "https://wyoleg.gov/Legislation/2025/HB0001"),
        ("NY", 2025, "a.00042", "A42", "https://www.nysenate.gov/legislation/bills/2025/A42"),
    ],
)
def test_bill_identity_and_derived_official_urls(state, session, bill, bill_number, url):
    note = normalize_fiscal_note({
        "state": state,
        "session": session,
        "bill_number": bill,
        "impacts": [],
    })
    assert note["bill_number"] == bill_number
    assert note["bill_id"] == f"{state.upper()}-{int(session)}-{bill_number}"
    assert note["official_url"] == url


def test_empty_impacts_yield_zero_totals():
    note = normalize_fiscal_note(ny_note(impacts=[]))
    assert note["fiscal_years"] == []
    assert note["revenue"] == {"rows": [], "by_year": {}, "total": Decimal(0)}
    assert note["net"] == {"by_year": {}, "total": Decimal(0)}


def test_supplied_official_url_is_kept():
    url = "https://www.myfloridahouse.gov/Sections/Bills/billsdetail.aspx?BillId=1"
    note = normalize_fiscal_note({
        "state": "FL", "session": 2025, "bill_number": "HB 1", "url": url, "impacts": [],
    })
    assert note["official_url"] == url


@pytest.mark.parametrize(
    "url",
    [
        "http://wyoleg.gov/Legislation/2025/HB0001",
        "https://example.com/Legislation/2025/HB0001",
        "https://user@wyoleg.gov/Legislation/2025/HB0001",
        "https://www.flsenate.gov/Session/Bill/2025/1",
    ],
)
def test_non_official_urls_are_rejected(url):
    with pytest.raises(ValueError, match="official WY"):
        normalize_fiscal_note({
            "state": "WY", "session": 2025, "bill_number": "HB1", "url": url, "impacts": [],
        })


def test_names_and_commentary_are_not_copied():
    payload = ny_note(prepared_by="Analyst Name", sponsor="Sponsor Name", commentary="opinion")
    payload["impacts"][0]["note"] = "Analyst Name estimate"
    note = normalize_fiscal_note(payload)
    assert "Name" not in repr(note)
    assert "opinion" not in repr(note)


def test_input_is_not_mutated_and_output_is_deterministic():
    payload = ny_note()
    snapshot = copy.deepcopy(payload)
    first = normalize_fiscal_note(payload)
    reordered = ny_note(impacts=list(reversed(payload["impacts"])))
    assert normalize_fiscal_note(reordered) == first
    assert payload == snapshot


@pytest.mark.parametrize(
    "value, expected",
    [
        (2026, "FY2026"),
        ("fy2026", "FY2026"),
        ("FY 2025-26", "FY2026"),
        ("2025/2026", "FY2026"),
        ("1999-00", "FY2000"),
    ],
)
def test_fiscal_year_forms(value, expected):
    note = normalize_fiscal_note(ny_note(impacts=[
        {"fiscal_year": value, "category": "revenue", "amount": 1},
    ]))
    assert note["fiscal_years"] == [expected]


@pytest.mark.parametrize("value", ["2025-27", "FY26", "next year", True, 2026.0])
def test_invalid_fiscal_years_are_rejected(value):
    with pytest.raises((TypeError, ValueError)):
        normalize_fiscal_note(ny_note(impacts=[
            {"fiscal_year": value, "category": "revenue", "amount": 1},
        ]))


@pytest.mark.parametrize(
    "amount, error",
    [
        (1.5, TypeError),
        (True, TypeError),
        ("NaN", ValueError),
        ("Infinity", ValueError),
        ("12 34", ValueError),
        ("(-5)", ValueError),
        ("", ValueError),
    ],
)
def test_invalid_amounts_are_rejected(amount, error):
    with pytest.raises(error):
        normalize_fiscal_note(ny_note(impacts=[
            {"fiscal_year": 2026, "category": "revenue", "amount": amount},
        ]))


def test_negative_zero_is_canonical():
    note = normalize_fiscal_note(ny_note(impacts=[
        {"fiscal_year": 2026, "category": "revenue", "amount": "-0.00"},
    ]))
    assert not note["revenue"]["total"].is_signed()


@pytest.mark.parametrize(
    "overrides, match",
    [
        ({"state": "TX"}, "unsupported state"),
        ({"session": 25}, "session year"),
        ({"session": True}, "session"),
        ({"bill_number": "HB 12"}, "bill_number"),
        ({"bill_number": "S 0"}, "positive"),
        ({"impacts": "revenue"}, "impacts"),
        ({"impacts": [{"fiscal_year": 2026, "category": "grants", "amount": 1}]}, "category"),
        ({"impacts": [{"fiscal_year": 2026, "amount": 1}]}, "missing category"),
        ({"impacts": [{"fiscal_year": 2026, "category": "revenue", "fund": " ", "amount": 1}]}, "fund"),
    ],
)
def test_invalid_payloads_are_rejected(overrides, match):
    with pytest.raises((TypeError, ValueError), match=match):
        normalize_fiscal_note(ny_note(**overrides))


def test_sc_session_must_be_assembly_number():
    with pytest.raises(ValueError, match="General Assembly"):
        normalize_fiscal_note({"state": "SC", "session": 0, "bill_number": "S 1", "impacts": []})


def test_missing_fields_and_non_mapping_rejected():
    payload = ny_note()
    del payload["bill_number"]
    with pytest.raises(ValueError, match="missing bill_number"):
        normalize_fiscal_note(payload)
    with pytest.raises(TypeError):
        normalize_fiscal_note(["NY"])


def test_duplicate_cells_are_rejected():
    impacts = [
        {"fiscal_year": "FY2026", "category": "revenue", "amount": 1},
        {"fiscal_year": "2025-26", "category": "revenues", "fund": "All Funds", "amount": 2},
    ]
    with pytest.raises(ValueError, match="duplicate"):
        normalize_fiscal_note(ny_note(impacts=impacts))


def test_diff_reports_changed_new_removed_cells_and_totals():
    before = ny_note()
    after = ny_note(impacts=[
        {"fiscal_year": "FY2026", "category": "revenue", "fund": "General Fund", "amount": "1250000.10"},
        {"fiscal_year": "FY2027", "category": "revenue", "fund": "General Fund", "amount": "950000.00"},
        {"fiscal_year": "FY2027", "category": "expenditure", "amount": "-500.05"},
        {"fiscal_year": "FY2028", "category": "expenditure", "fund": "Capital", "amount": "75.25"},
    ])
    result = diff_fiscal_notes(before, after)
    assert result["bill_id"] == "NY-2025-S1234"
    assert result["official_url"] == "https://www.nysenate.gov/legislation/bills/2025/S1234"
    assert result["changes"] == [
        {"category": "expenditure", "fund": "Capital", "fiscal_year": "FY2028", "status": "new",
         "before": Decimal(0), "after": Decimal("75.25"), "delta": Decimal("75.25")},
        {"category": "expenditure", "fund": "Special Revenue", "fiscal_year": "FY2026", "status": "removed",
         "before": Decimal("0.20"), "after": Decimal(0), "delta": Decimal("-0.20")},
        {"category": "revenue", "fund": "General Fund", "fiscal_year": "FY2027", "status": "changed",
         "before": Decimal("900000"), "after": Decimal("950000.00"), "delta": Decimal("50000.00")},
    ]
    assert result["totals"]["revenue"] == {
        "before": Decimal("2150000.10"), "after": Decimal("2200000.10"), "delta": Decimal("50000.00"),
    }
    assert result["totals"]["expenditure"] == {
        "before": Decimal("-499.85"), "after": Decimal("-424.80"), "delta": Decimal("75.05"),
    }
    assert result["totals"]["net"] == {
        "before": Decimal("2150499.95"), "after": Decimal("2200424.90"), "delta": Decimal("49924.95"),
    }


def test_diff_identical_notes_has_no_changes():
    result = diff_fiscal_notes(ny_note(), ny_note(bill_number="S.01234"))
    assert result["changes"] == []
    assert result["totals"]["net"]["delta"] == Decimal(0)


def test_diff_rejects_different_bills():
    with pytest.raises(ValueError, match="different bills"):
        diff_fiscal_notes(ny_note(), ny_note(bill_number="S 1235"))
