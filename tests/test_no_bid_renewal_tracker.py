"""Deterministic tests for no-bid renewal chain tracking."""

from __future__ import annotations

import copy
import dataclasses
from datetime import date, datetime

import pytest

from subnet_contracts.sunlight.no_bid_renewal_tracker import RenewalLink, trackNoBidRenewals


def _award(award_id, award_date, vendor="Acme Paving", competitive=False, **fields):
    return {
        "id": award_id,
        "requirement": "Road Resurfacing",
        "vendor": vendor,
        "date": award_date,
        "competitive": competitive,
        **fields,
    }


def _chain(links):
    return [(link.chain_id, link.previous_award_id, link.award_id) for link in links]


# --- happy paths ---------------------------------------------------------


def test_competitive_award_followed_by_no_bid_renewals_forms_one_chain():
    links = trackNoBidRenewals(
        [
            _award("A1", "2022-01-15", competitive=True),
            _award("A2", "2023-01-10"),
            _award("A3", "2024-01-20"),
        ],
        {},
    )

    assert links == [
        RenewalLink(
            requirement="Road Resurfacing",
            vendor="Acme Paving",
            chain_id="A1",
            origin_competitive=True,
            position=1,
            chain_length=2,
            previous_award_id="A1",
            award_id="A2",
            previous_date=date(2022, 1, 15),
            award_date=date(2023, 1, 10),
            gap_days=360,
        ),
        RenewalLink(
            requirement="Road Resurfacing",
            vendor="Acme Paving",
            chain_id="A1",
            origin_competitive=True,
            position=2,
            chain_length=2,
            previous_award_id="A2",
            award_id="A3",
            previous_date=date(2023, 1, 10),
            award_date=date(2024, 1, 20),
            gap_days=375,
        ),
    ]


def test_options_default_to_none():
    links = trackNoBidRenewals([_award("A1", "2022-01-01"), _award("A2", "2023-01-01")])

    assert _chain(links) == [("A1", "A1", "A2")]
    assert links[0].origin_competitive is False


def test_competitive_award_breaks_chain_and_starts_a_new_one():
    links = trackNoBidRenewals(
        [
            _award("A1", "2020-01-01", competitive=True),
            _award("A2", "2021-01-01"),
            _award("A3", "2022-01-01", competitive=True),
            _award("A4", "2023-01-01"),
        ],
        {},
    )

    assert _chain(links) == [("A1", "A1", "A2"), ("A3", "A3", "A4")]
    assert [link.chain_length for link in links] == [1, 1]


def test_vendor_change_breaks_chain():
    links = trackNoBidRenewals(
        [
            _award("A1", "2020-01-01"),
            _award("A2", "2021-01-01"),
            _award("A3", "2022-01-01", vendor="Beta Asphalt"),
            _award("A4", "2023-01-01", vendor="Beta Asphalt"),
        ],
        {},
    )

    assert _chain(links) == [("A1", "A1", "A2"), ("A3", "A3", "A4")]
    assert [link.vendor for link in links] == ["Acme Paving", "Beta Asphalt"]


def test_requirements_are_tracked_independently_and_sorted():
    links = trackNoBidRenewals(
        [
            _award("S1", "2020-01-01", requirement="snow removal"),
            _award("R1", "2020-06-01"),
            _award("S2", "2021-01-01", requirement="Snow  Removal "),
            _award("R2", "2021-06-01"),
        ],
        {},
    )

    assert _chain(links) == [("R1", "R1", "R2"), ("S1", "S1", "S2")]
    assert links[1].requirement == "snow removal"


def test_names_are_normalized_for_matching():
    links = trackNoBidRenewals(
        [
            _award("A1", "2020-01-01", vendor="Acme  Paving"),
            _award("A2", "2021-01-01", vendor=" ACME paving "),
        ],
        {},
    )

    assert _chain(links) == [("A1", "A1", "A2")]
    assert links[0].vendor == "Acme Paving"


def test_date_and_datetime_inputs_are_accepted():
    links = trackNoBidRenewals(
        [_award("A1", date(2020, 1, 1)), _award("A2", datetime(2020, 3, 1, 9, 30))],
        {},
    )

    assert links[0].award_date == date(2020, 3, 1)
    assert links[0].gap_days == 60


def test_integer_ids_are_stringified():
    links = trackNoBidRenewals([_award(1, "2020-01-01"), _award(2, "2021-01-01")], {})

    assert _chain(links) == [("1", "1", "2")]


# --- options -------------------------------------------------------------


def test_max_gap_days_breaks_chain_when_exceeded():
    awards = [
        _award("A1", "2020-01-01"),
        _award("A2", "2020-12-31"),
        _award("A3", "2022-06-01"),
        _award("A4", "2023-06-01"),
    ]

    assert _chain(trackNoBidRenewals(awards, {"max_gap_days": 365})) == [
        ("A1", "A1", "A2"),
        ("A3", "A3", "A4"),
    ]
    assert len(trackNoBidRenewals(awards, {"max_gap_days": None})) == 3


def test_max_gap_days_is_inclusive():
    awards = [_award("A1", "2020-01-01"), _award("A2", "2020-01-31")]

    assert len(trackNoBidRenewals(awards, {"max_gap_days": 30})) == 1
    assert trackNoBidRenewals(awards, {"max_gap_days": 29}) == []


def test_min_renewals_filters_short_chains():
    awards = [
        _award("A1", "2020-01-01"),
        _award("A2", "2021-01-01"),
        _award("A3", "2022-01-01", competitive=True),
        _award("A4", "2023-01-01"),
        _award("A5", "2024-01-01"),
    ]

    assert _chain(trackNoBidRenewals(awards, {"min_renewals": 2})) == [
        ("A3", "A3", "A4"),
        ("A3", "A4", "A5"),
    ]
    assert trackNoBidRenewals(awards, {"min_renewals": 3}) == []


# --- edge cases ----------------------------------------------------------


def test_empty_history_returns_empty_list():
    assert trackNoBidRenewals([], {}) == []


def test_single_award_has_no_renewals():
    assert trackNoBidRenewals([_award("A1", "2020-01-01")], {}) == []


def test_all_competitive_awards_have_no_renewals():
    awards = [_award(f"A{i}", f"202{i}-01-01", competitive=True) for i in range(4)]

    assert trackNoBidRenewals(awards, {}) == []


def test_result_is_independent_of_input_order():
    awards = [
        _award("A1", "2020-01-01", competitive=True),
        _award("A2", "2021-01-01"),
        _award("A3", "2022-01-01"),
        _award("B1", "2020-01-01", requirement="Janitorial", vendor="Clean Co"),
        _award("B2", "2021-01-01", requirement="Janitorial", vendor="Clean Co"),
    ]

    expected = trackNoBidRenewals(awards, {})
    assert trackNoBidRenewals(list(reversed(awards)), {}) == expected
    assert trackNoBidRenewals(awards[2:] + awards[:2], {}) == expected


def test_same_day_awards_are_ordered_by_id():
    links = trackNoBidRenewals(
        [_award("B", "2020-01-01"), _award("A", "2020-01-01", competitive=True)],
        {},
    )

    assert _chain(links) == [("A", "A", "B")]
    assert links[0].gap_days == 0


def test_inputs_are_not_mutated():
    awards = [_award("A1", "2020-01-01"), _award("A2", "2021-01-01")]
    options = {"max_gap_days": 400}
    snapshot = copy.deepcopy((awards, options))

    trackNoBidRenewals(awards, options)

    assert (awards, options) == snapshot


def test_links_are_frozen():
    link = trackNoBidRenewals([_award("A1", "2020-01-01"), _award("A2", "2021-01-01")])[0]

    with pytest.raises(dataclasses.FrozenInstanceError):
        link.award_id = "X"


def test_accepts_generator_input():
    links = trackNoBidRenewals(_award(f"A{i}", f"202{i}-01-01") for i in range(3))

    assert [link.position for link in links] == [1, 2]


# --- validation ----------------------------------------------------------


@pytest.mark.parametrize("awards", [None, "awards", {"id": "A1"}, 5])
def test_rejects_non_iterable_awards(awards):
    with pytest.raises(TypeError):
        trackNoBidRenewals(awards, {})


def test_rejects_non_mapping_award():
    with pytest.raises(TypeError, match=r"awards\[0\]"):
        trackNoBidRenewals([["A1"]], {})


@pytest.mark.parametrize("key", ["id", "requirement", "vendor", "date", "competitive"])
def test_rejects_missing_fields(key):
    award = _award("A1", "2020-01-01")
    del award[key]

    with pytest.raises(ValueError, match=key):
        trackNoBidRenewals([award], {})


@pytest.mark.parametrize(
    ("field", "value", "error"),
    [
        ("id", True, TypeError),
        ("id", 1.5, TypeError),
        ("id", "  ", ValueError),
        ("vendor", "", ValueError),
        ("vendor", None, TypeError),
        ("requirement", "   ", ValueError),
        ("date", "2020-13-01", ValueError),
        ("date", 20200101, TypeError),
        ("competitive", "yes", TypeError),
        ("competitive", 1, TypeError),
    ],
)
def test_rejects_invalid_fields(field, value, error):
    award = _award("A1", "2020-01-01")
    award[field] = value

    with pytest.raises(error, match=field):
        trackNoBidRenewals([award], {})


def test_rejects_duplicate_ids():
    with pytest.raises(ValueError, match="duplicate"):
        trackNoBidRenewals([_award("A1", "2020-01-01"), _award("A1", "2021-01-01")], {})


@pytest.mark.parametrize(
    ("options", "error"),
    [
        ([("max_gap_days", 1)], TypeError),
        ({"unknown": 1}, ValueError),
        ({"max_gap_days": -1}, ValueError),
        ({"max_gap_days": 1.5}, TypeError),
        ({"max_gap_days": True}, TypeError),
        ({"min_renewals": 0}, ValueError),
        ({"min_renewals": "2"}, TypeError),
    ],
)
def test_rejects_invalid_options(options, error):
    with pytest.raises(error):
        trackNoBidRenewals([_award("A1", "2020-01-01")], options)
