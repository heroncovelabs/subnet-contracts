import copy
from datetime import date, datetime

import pytest

from subnet_contracts.sunlight.bid_protest_outcome_tracker import (
    ProtestOutcome,
    ProtestOutcomeRecord,
    trackBidProtestOutcomes,
)


def _protest(protest_id, outcome, agency="Army", fiscal_year=2024, **extra):
    record = {"protest_id": protest_id, "agency": agency, "outcome": outcome, "fiscal_year": fiscal_year}
    record.update(extra)
    return record


def test_counts_outcomes_and_sustain_rate_for_one_group():
    protests = [
        _protest("B-1", "sustained"),
        _protest("B-2", "denied"),
        _protest("B-3", "denied"),
        _protest("B-4", "dismissed"),
        _protest("B-5", "withdrawn"),
    ]

    assert trackBidProtestOutcomes(protests) == [
        ProtestOutcomeRecord(
            agency="Army",
            fiscal_year=2024,
            sustained=1,
            denied=2,
            dismissed=1,
            withdrawn=1,
            total=5,
            merits_decisions=3,
            sustain_rate=0.3333,
            protest_ids=("B-1", "B-2", "B-3", "B-4", "B-5"),
        )
    ]


def test_groups_by_agency_and_fiscal_year_in_sorted_order():
    protests = [
        _protest("B-1", "sustained", agency="Navy", fiscal_year=2023),
        _protest("B-2", "denied", agency="Army", fiscal_year=2024),
        _protest("B-3", "sustained", agency="Army", fiscal_year=2023),
        _protest("B-4", "denied", agency="Navy", fiscal_year=2023),
        _protest("B-5", "sustained", agency="Army", fiscal_year=2024),
    ]

    records = trackBidProtestOutcomes(protests)

    assert [(r.agency, r.fiscal_year) for r in records] == [
        ("Army", 2023),
        ("Army", 2024),
        ("Navy", 2023),
    ]
    assert [r.sustain_rate for r in records] == [1.0, 0.5, 0.5]
    assert [r.protest_ids for r in records] == [("B-3",), ("B-2", "B-5"), ("B-1", "B-4")]


def test_result_is_independent_of_input_order():
    protests = [
        _protest("B-1", "sustained", agency="Navy"),
        _protest("B-2", "denied", agency="Army"),
        _protest("B-3", "withdrawn", agency="Army", fiscal_year=2022),
        _protest("B-4", "dismissed", agency="Navy"),
    ]

    assert trackBidProtestOutcomes(protests) == trackBidProtestOutcomes(list(reversed(protests)))


def test_sustain_rate_is_none_without_merits_decisions():
    protests = [_protest("B-1", "dismissed"), _protest("B-2", "withdrawn")]

    [record] = trackBidProtestOutcomes(protests)

    assert record.merits_decisions == 0
    assert record.sustain_rate is None
    assert record.total == 2


def test_dismissed_and_withdrawn_do_not_dilute_sustain_rate():
    protests = [
        _protest("B-1", "sustained"),
        _protest("B-2", "denied"),
        _protest("B-3", "dismissed"),
        _protest("B-4", "dismissed"),
        _protest("B-5", "withdrawn"),
    ]

    [record] = trackBidProtestOutcomes(protests)

    assert record.sustain_rate == 0.5


def test_empty_input_returns_empty_list():
    assert trackBidProtestOutcomes([]) == []
    assert trackBidProtestOutcomes(iter(())) == []


def test_accepts_enum_and_case_insensitive_outcomes():
    protests = [
        _protest("B-1", ProtestOutcome.SUSTAINED),
        _protest("B-2", "  DENIED "),
        _protest("B-3", "Withdrawn"),
    ]

    [record] = trackBidProtestOutcomes(protests)

    assert (record.sustained, record.denied, record.withdrawn) == (1, 1, 1)


def test_agency_and_protest_id_whitespace_is_collapsed():
    protests = [
        _protest(" B-1 ", "sustained", agency="  Department  of   Energy "),
        _protest("B-2", "denied", agency="Department of Energy"),
    ]

    [record] = trackBidProtestOutcomes(protests)

    assert record.agency == "Department of Energy"
    assert record.protest_ids == ("B-1", "B-2")


@pytest.mark.parametrize(
    ("decision_date", "expected_year"),
    [
        ("2023-09-30", 2023),
        ("2023-10-01", 2024),
        (date(2024, 3, 15), 2024),
        ("2024-12-31", 2025),
    ],
)
def test_fiscal_year_derived_from_decision_date(decision_date, expected_year):
    protests = [{"protest_id": "B-1", "agency": "GSA", "outcome": "denied", "decision_date": decision_date}]

    [record] = trackBidProtestOutcomes(protests)

    assert record.fiscal_year == expected_year


def test_matching_fiscal_year_and_decision_date_are_accepted():
    protests = [_protest("B-1", "denied", fiscal_year=2024, decision_date="2023-11-02")]

    [record] = trackBidProtestOutcomes(protests)

    assert record.fiscal_year == 2024


def test_mismatched_fiscal_year_and_decision_date_raise():
    with pytest.raises(ValueError, match="does not match decision_date"):
        trackBidProtestOutcomes([_protest("B-1", "denied", fiscal_year=2023, decision_date="2023-11-02")])


def test_input_is_not_mutated():
    protests = [_protest("B-1", " Sustained "), _protest("B-2", "denied", agency=" Navy ")]
    snapshot = copy.deepcopy(protests)

    trackBidProtestOutcomes(protests)

    assert protests == snapshot


def test_records_are_frozen():
    [record] = trackBidProtestOutcomes([_protest("B-1", "denied")])

    with pytest.raises(AttributeError):
        record.sustained = 5


def test_duplicate_protest_id_raises():
    with pytest.raises(ValueError, match="duplicate protest_id 'B-1'"):
        trackBidProtestOutcomes([_protest("B-1", "denied"), _protest(" B-1", "sustained")])


@pytest.mark.parametrize("protests", [{"protest_id": "B-1"}, "B-1", b"B-1", 42, None])
def test_rejects_non_iterable_containers(protests):
    with pytest.raises(TypeError, match="iterable of mappings"):
        trackBidProtestOutcomes(protests)


def test_rejects_non_mapping_entries():
    with pytest.raises(TypeError, match=r"protests\[0\] must be a mapping"):
        trackBidProtestOutcomes([("B-1", "denied")])


@pytest.mark.parametrize("field", ["protest_id", "agency", "outcome"])
def test_missing_required_field_raises(field):
    record = _protest("B-1", "denied")
    del record[field]

    with pytest.raises(ValueError, match=f"missing '{field}'"):
        trackBidProtestOutcomes([record])


def test_missing_fiscal_year_and_decision_date_raises():
    record = _protest("B-1", "denied")
    del record["fiscal_year"]

    with pytest.raises(ValueError, match="missing 'fiscal_year' or 'decision_date'"):
        trackBidProtestOutcomes([record])


@pytest.mark.parametrize("field", ["protest_id", "agency"])
def test_blank_text_raises(field):
    with pytest.raises(ValueError, match="non-empty string"):
        trackBidProtestOutcomes([_protest("B-1", "denied") | {field: "   "}])


def test_non_string_agency_raises_type_error():
    with pytest.raises(TypeError, match="agency must be a string"):
        trackBidProtestOutcomes([_protest("B-1", "denied", agency=7)])


def test_unknown_outcome_raises():
    with pytest.raises(ValueError, match="not a known protest outcome"):
        trackBidProtestOutcomes([_protest("B-1", "pending")])


def test_non_string_outcome_raises_type_error():
    with pytest.raises(TypeError, match="outcome must be a string or ProtestOutcome"):
        trackBidProtestOutcomes([_protest("B-1", 1)])


@pytest.mark.parametrize("fiscal_year", ["2024", 2024.0, True])
def test_non_int_fiscal_year_raises_type_error(fiscal_year):
    with pytest.raises(TypeError, match="fiscal_year must be an int"):
        trackBidProtestOutcomes([_protest("B-1", "denied", fiscal_year=fiscal_year)])


@pytest.mark.parametrize("fiscal_year", [0, -2024])
def test_non_positive_fiscal_year_raises(fiscal_year):
    with pytest.raises(ValueError, match="fiscal_year must be positive"):
        trackBidProtestOutcomes([_protest("B-1", "denied", fiscal_year=fiscal_year)])


def test_invalid_decision_date_string_raises():
    record = {"protest_id": "B-1", "agency": "GSA", "outcome": "denied", "decision_date": "2024-02-30"}

    with pytest.raises(ValueError, match="not a valid YYYY-MM-DD date"):
        trackBidProtestOutcomes([record])


@pytest.mark.parametrize("decision_date", [datetime(2024, 1, 1, 12, 0), 20240101])
def test_wrong_decision_date_type_raises(decision_date):
    record = {"protest_id": "B-1", "agency": "GSA", "outcome": "denied", "decision_date": decision_date}

    with pytest.raises(TypeError, match="decision_date must be a date"):
        trackBidProtestOutcomes([record])
