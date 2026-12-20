"""Deterministic tests for emergency-procurement waiver pattern detection."""

from __future__ import annotations

import copy
from datetime import date, datetime
from decimal import Decimal, localcontext

import pytest

from subnet_contracts.sunlight.emergency_waiver_pattern_detector import (
    DEFAULT_THRESHOLDS,
    SIGNAL_HIGH_VALUE,
    SIGNAL_NOT_IN_EMERGENCY,
    SIGNAL_REPEATED_USE,
    SIGNALS,
    EmergencyWaiverPattern,
    Thresholds,
    detectEmergencyWaiverPatterns,
)


def award(**overrides) -> dict:
    data = {
        "agency": "Department of Testing",
        "justification_code": "FAR 6.302-2",
        "amount": "1000",
    }
    data.update(overrides)
    return data


# --- module surface ---------------------------------------------------------


def test_exports_and_constants():
    assert SIGNALS == (SIGNAL_HIGH_VALUE, SIGNAL_NOT_IN_EMERGENCY, SIGNAL_REPEATED_USE)
    assert set(DEFAULT_THRESHOLDS) == {
        "high_value_amount",
        "repeat_min_awards",
        "repeat_min_share",
    }
    assert Thresholds().as_dict() == dict(DEFAULT_THRESHOLDS)


def test_empty_input_returns_empty_tuple():
    assert detectEmergencyWaiverPatterns([]) == ()
    assert detectEmergencyWaiverPatterns(iter([])) == ()


def test_awards_without_signals_are_not_returned():
    awards = [
        award(justification_code="A", amount="10"),
        award(justification_code="B", amount="20"),
    ]
    assert detectEmergencyWaiverPatterns(awards, thresholds={"repeat_min_share": "0.9"}) == ()


# --- normalization ----------------------------------------------------------


def test_pattern_fields_are_normalized():
    created = detectEmergencyWaiverPatterns(
        [
            award(
                award_id="  W-1 ",
                agency="  Department   of Testing ",
                justification_code=" far  6.302-2 ",
                justification_text="  National   emergency  ",
                amount=" $300,000.50 ",
                award_date="2024-03-04",
                in_emergency=True,
            )
        ]
    )
    assert len(created) == 1
    pattern = created[0]
    assert isinstance(pattern, EmergencyWaiverPattern)
    assert pattern == EmergencyWaiverPattern(
        award_index=0,
        award_id="W-1",
        agency="Department of Testing",
        justification_code="far 6.302-2",
        justification_text="National emergency",
        amount="300000.50",
        award_date="2024-03-04",
        in_emergency=True,
        agency_award_count=1,
        agency_award_total="300000.50",
        justification_share="1.0000",
        signals=(SIGNAL_HIGH_VALUE, SIGNAL_REPEATED_USE),
    )


def test_field_aliases_are_accepted():
    patterns = detectEmergencyWaiverPatterns(
        [
            {
                "awarding_agency": "Alias Agency",
                "justification": "69A-1",
                "contract_id": "C-1",
                "amount": "500000",
            },
            {
                "department": "Alias Agency",
                "authority_code": "69A-1",
                "id": "C-2",
                "amount": "10",
                "in_emergency": False,
            },
        ],
        thresholds={"repeat_min_awards": 5, "repeat_min_share": "0.9"},
    )
    assert [p.award_id for p in patterns] == ["C-1", "C-2"]
    assert all(p.agency == "Alias Agency" for p in patterns)
    assert all(p.justification_code == "69A-1" for p in patterns)


def test_alternative_code_alias():
    patterns = detectEmergencyWaiverPatterns(
        [{"agency": "A", "code": "E-9", "amount": "5"}]
    )
    assert len(patterns) == 1
    assert patterns[0].justification_code == "E-9"


@pytest.mark.parametrize(
    ("amount", "expected"),
    [
        (Decimal("10"), "10.00"),
        (10, "10.00"),
        ("10", "10.00"),
        ("10.00", "10.00"),
        ("$10", "10.00"),
        (" 10 ", "10.00"),
        ("1e1", "10.00"),
        ("00010", "10.00"),
        ("10.5", "10.50"),
    ],
)
def test_amount_accepts_decimal_int_and_string(amount, expected):
    patterns = detectEmergencyWaiverPatterns([award(award_id="a", amount=amount)])
    assert patterns[0].amount == expected
    assert patterns[0].signals == (SIGNAL_REPEATED_USE,)


def test_amount_defaults_to_zero_when_missing():
    patterns = detectEmergencyWaiverPatterns([award(amount=None)])
    assert patterns[0].amount == "0"
    assert patterns[0].agency_award_total == "0"


def test_amount_is_rounded_half_up_to_cents():
    patterns = detectEmergencyWaiverPatterns(
        [award(amount="1000.005"), award(amount="1000.004")],
        thresholds={"high_value_amount": "5000"},
    )
    assert [p.amount for p in patterns] == ["1000.01", "1000.00"]
    assert patterns[0].agency_award_total == "2000.01"


def test_signed_zero_amount_is_canonical():
    patterns = detectEmergencyWaiverPatterns([award(amount=Decimal("-0.00"))])
    assert patterns[0].amount == "0"
    assert patterns[0].agency_award_total == "0"


def test_dates_accept_date_and_iso_strings():
    patterns = detectEmergencyWaiverPatterns(
        [
            award(amount="500000", award_date=date(2024, 1, 2)),
            award(amount="500000", award_date="2024-01-03"),
            award(amount="500000", award_date=None),
        ]
    )
    assert [(p.award_date, p.award_index) for p in patterns] == [
        ("2024-01-02", 0),
        ("2024-01-03", 1),
        (None, 2),
    ]


def test_blank_justification_text_becomes_none():
    patterns = detectEmergencyWaiverPatterns(
        [award(amount="500000", justification_text="   ")]
    )
    assert patterns[0].justification_text is None


def test_whitespace_only_award_id_is_treated_as_absent():
    patterns = detectEmergencyWaiverPatterns(
        [award(amount="500000", award_id="   "), award(amount="500000", award_id=None)]
    )
    assert [p.award_id for p in patterns] == [None, None]


# --- grouping ---------------------------------------------------------------


def test_agency_and_code_matching_ignore_case_and_whitespace():
    awards = [
        award(agency="Dept  A", justification_code="FAR  6.302-2", amount="10"),
        award(agency="dept a", justification_code="far 6.302-2", amount="20"),
        award(agency="DEPT A", justification_code="Far 6.302-2", amount="30"),
    ]
    patterns = detectEmergencyWaiverPatterns(awards)
    assert len(patterns) == 3
    assert all(p.agency == "Dept A" for p in patterns)
    assert all(p.justification_code == "FAR 6.302-2" for p in patterns)
    assert all(p.agency_award_count == 3 for p in patterns)
    assert all(p.agency_award_total == "60.00" for p in patterns)
    assert all(p.justification_share == "1.0000" for p in patterns)
    assert all(p.signals == (SIGNAL_REPEATED_USE,) for p in patterns)


def test_groups_are_per_agency_and_code():
    awards = [
        award(agency="Dept A", justification_code="X", amount="10"),
        award(agency="Dept A", justification_code="X", amount="10"),
        award(agency="Dept A", justification_code="Y", amount="10"),
        award(agency="Dept B", justification_code="X", amount="10"),
        award(agency="Dept C", justification_code="X", amount="10"),
    ]
    # Dept A's X group is 2 of 3 (above 50%) and is repeated.  Dept B and
    # Dept C each made a single X award: 1 of 1 is repeated by share too, so
    # 3 of the 5 awards are patterns.  Dept A's Y award is 1 of 3 and is not.
    patterns = detectEmergencyWaiverPatterns(awards)
    assert [p.award_index for p in patterns] == [0, 1, 3, 4]
    dept_a = [p for p in patterns if p.agency == "Dept A"]
    assert [p.award_index for p in dept_a] == [0, 1]
    assert all(p.agency_award_count == 2 for p in dept_a)
    assert all(p.agency_award_total == "20.00" for p in dept_a)
    assert all(p.justification_share == "0.6667" for p in dept_a)
    for index, agency in ((3, "Dept B"), (4, "Dept C")):
        match = [p for p in patterns if p.award_index == index][0]
        assert match.agency == agency
        assert match.agency_award_count == 1
        assert match.agency_award_total == "10.00"
        assert match.justification_share == "1.0000"

    # Without the count rule, share alone keeps the 2-of-3 X group (66.7%) and
    # the two lone awards (1 of 1 each); Dept A's Y award remains below 50%.
    patterns = detectEmergencyWaiverPatterns(awards, thresholds={"repeat_min_awards": 3})
    assert [p.award_index for p in patterns] == [0, 1, 3, 4]


# --- high value -------------------------------------------------------------


def test_high_value_is_inclusive_at_threshold():
    awards = [
        award(justification_code="X", award_id="below", amount="249999.99"),
        award(justification_code="X", award_id="at", amount="250000"),
        award(justification_code="X", award_id="above", amount="250000.01"),
    ] + [award(justification_code=f"O{i}", award_id=f"o{i}", amount="1") for i in range(5)]
    # X is 3 of 8, so repeat_min_awards=10 removes the count rule and the
    # share rule does not apply; only the high-value signal remains.
    patterns = detectEmergencyWaiverPatterns(awards, thresholds={"repeat_min_awards": 10})
    assert [p.award_id for p in patterns] == ["at", "above"]
    assert all(p.signals == (SIGNAL_HIGH_VALUE,) for p in patterns)


def test_high_value_threshold_can_be_overridden_or_zero():
    awards = [
        award(justification_code="X", amount="0"),
        award(justification_code="X", amount="0"),
        award(justification_code="Y", amount="5"),
        award(justification_code="Z", amount="5"),
    ]
    # Every award meets a zero threshold; the X awards are repeated by count
    # (2 >= 2) with repeat_min_awards lowered, while Y and Z are not.
    patterns = detectEmergencyWaiverPatterns(
        awards, thresholds={"high_value_amount": 0, "repeat_min_awards": 2}
    )
    assert [(p.amount, p.signals) for p in patterns] == [
        ("0", (SIGNAL_HIGH_VALUE, SIGNAL_REPEATED_USE)),
        ("0", (SIGNAL_HIGH_VALUE, SIGNAL_REPEATED_USE)),
        ("5.00", (SIGNAL_HIGH_VALUE,)),
        ("5.00", (SIGNAL_HIGH_VALUE,)),
    ]

    # With the repeat rules disabled and a threshold above every award,
    # nothing meets the high-value threshold and nothing is repeated.
    patterns = detectEmergencyWaiverPatterns(
        awards, thresholds={"high_value_amount": "1000000", "repeat_min_awards": 10}
    )
    assert patterns == ()

    # With the default repeat thresholds, only the two X awards form a
    # repeated group (2 >= 3 is false, but 2 of 4 is exactly half);
    # lowering the count resolves it.
    patterns = detectEmergencyWaiverPatterns(
        awards, thresholds={"high_value_amount": "1000000", "repeat_min_awards": 2}
    )
    assert [(p.amount, p.signals) for p in patterns] == [
        ("0", (SIGNAL_REPEATED_USE,)),
        ("0", (SIGNAL_REPEATED_USE,)),
    ]


# --- emergency flag ---------------------------------------------------------


def test_not_in_emergency_signal():
    awards = [
        award(justification_code="X", award_id="no", amount="1", in_emergency=False),
        award(justification_code="Y", award_id="yes", amount="1", in_emergency=True),
        award(justification_code="Z", award_id="unknown", amount="1"),
    ]
    patterns = detectEmergencyWaiverPatterns(awards)
    assert [(p.award_id, p.in_emergency, p.signals) for p in patterns] == [
        ("no", False, (SIGNAL_NOT_IN_EMERGENCY,)),
    ]
    assert [(p.award_id, p.in_emergency) for p in patterns] == [("no", False)]


# --- repeated use -----------------------------------------------------------


def test_repeated_use_by_count_flags_every_award_in_group():
    awards = [
        award(justification_code="X", amount="1"),
        award(justification_code="X", amount="2"),
        award(justification_code="X", amount="3"),
        award(justification_code="Y", amount="4"),
    ]
    patterns = detectEmergencyWaiverPatterns(awards)
    assert [(p.award_index, p.signals) for p in patterns] == [
        (0, (SIGNAL_REPEATED_USE,)),
        (1, (SIGNAL_REPEATED_USE,)),
        (2, (SIGNAL_REPEATED_USE,)),
    ]
    assert all(p.agency_award_count == 3 for p in patterns)
    assert all(p.agency_award_total == "6.00" for p in patterns)
    assert all(p.justification_share == "0.7500" for p in patterns)


def test_repeated_use_by_share_requires_strict_majority_over_share():
    # 2 of 4 awards is exactly 50%, which does not exceed the default share.
    awards = [
        award(justification_code="X", amount="1"),
        award(justification_code="X", amount="1"),
        award(justification_code="Y", amount="1"),
        award(justification_code="Z", amount="1"),
    ]
    assert detectEmergencyWaiverPatterns(awards) == ()

    # 2 of 3 awards is 66.6...%, strictly above 50%.
    patterns = detectEmergencyWaiverPatterns(awards[:3])
    assert [p.award_index for p in patterns] == [0, 1]
    assert [p.signals for p in patterns] == [(SIGNAL_REPEATED_USE,)] * 2
    assert patterns[0].justification_share == "0.6667"
    assert patterns[0].agency_award_count == 2
    assert patterns[0].agency_award_total == "2.00"


def test_repeat_min_awards_overrides_share():
    awards = [
        award(justification_code="X", amount="1"),
        award(justification_code="X", amount="1"),
        award(justification_code="X", amount="1"),
    ] + [award(justification_code=f"O{i}", amount="1") for i in range(10)]
    # 3 of 13 is well below 50%, but reaches repeat_min_awards.
    patterns = detectEmergencyWaiverPatterns(awards)
    assert [p.award_index for p in patterns] == [0, 1, 2]

    # Raising repeat_min_awards leaves only the share rule.
    assert detectEmergencyWaiverPatterns(awards, thresholds={"repeat_min_awards": 4}) == ()


def test_repeat_min_share_is_configurable():
    awards = [
        award(justification_code="X", amount="1"),
        award(justification_code="X", amount="1"),
        award(justification_code="X", amount="1"),
        award(justification_code="Y", amount="1"),
        award(justification_code="Z", amount="1"),
    ]
    # Default: X is repeated by count too (3 >= 3).
    patterns = detectEmergencyWaiverPatterns(awards)
    assert [p.award_index for p in patterns] == [0, 1, 2]

    # With a high count threshold, 3 of 5 (60%) is still above 50%.
    patterns = detectEmergencyWaiverPatterns(awards, thresholds={"repeat_min_awards": 10})
    assert [p.award_index for p in patterns] == [0, 1, 2]

    # Raising the share above 60% leaves nothing repeated.
    patterns = detectEmergencyWaiverPatterns(
        awards, thresholds={"repeat_min_share": "0.75", "repeat_min_awards": 10}
    )
    assert patterns == ()

    # A single award is repeated once it exceeds a small enough share, but
    # Y and Z (20% each) are not.
    patterns = detectEmergencyWaiverPatterns(
        awards, thresholds={"repeat_min_share": "0.55", "repeat_min_awards": 10}
    )
    assert [p.award_index for p in patterns] == [0, 1, 2]


def test_share_is_relative_to_agency_not_whole_input():
    awards = [
        award(agency="Dept A", justification_code="X", amount="1"),
        award(agency="Dept A", justification_code="Y", amount="1"),
        award(agency="Dept A", justification_code="Z", amount="1"),
    ] + [
        award(agency="Dept B", justification_code="X", amount="1") for _ in range(8)
    ] + [
        award(agency="Dept B", justification_code=f"Y{i}", amount="1") for i in range(4)
    ]
    patterns = detectEmergencyWaiverPatterns(awards)
    # Dept A has only 1/3 X, so it is not repeated even though X is 9 of 15
    # across the whole input.  Dept B's X is 8 of 12 (2/3) and is repeated.
    assert [(p.agency, p.award_index) for p in patterns] == [
        ("Dept B", index) for index in range(3, 11)
    ]
    first = patterns[0]
    assert first.justification_share == "0.6667"
    assert first.agency_award_count == 8
    assert first.agency_award_total == "8.00"


def test_unflagged_awards_still_count_toward_agency_totals():
    awards = [
        award(justification_code="X", amount="1000000"),
        award(justification_code="Y", amount="1"),
        award(justification_code="Z", amount="1"),
        award(justification_code="W", amount="1"),
    ]
    patterns = detectEmergencyWaiverPatterns(awards)
    assert [p.award_index for p in patterns] == [0]
    assert patterns[0].justification_share == "0.2500"
    assert patterns[0].agency_award_count == 1
    assert patterns[0].agency_award_total == "1000000.00"


def test_repeat_count_counts_awards_per_code():
    awards = [
        award(justification_code="X", amount="1"),
        award(justification_code="X", amount="1"),
        award(justification_code="Y", amount="1"),
        award(justification_code="Y", amount="1"),
    ]
    # 2 of 4 does not exceed 50% share, so nothing is repeated yet.
    assert detectEmergencyWaiverPatterns(awards) == ()
    patterns = detectEmergencyWaiverPatterns(
        awards, thresholds={"repeat_min_share": "0.4"}
    )
    assert [p.award_index for p in patterns] == [0, 1, 2, 3]


# --- combined signals and ordering -----------------------------------------


def test_signals_are_reported_in_canonical_order():
    patterns = detectEmergencyWaiverPatterns(
        [
            award(award_id="a", amount="500000", in_emergency=False),
            award(award_id="b", amount="1", in_emergency=False),
            award(award_id="c", amount="1", in_emergency=True),
        ]
    )
    assert [(p.award_id, p.signals) for p in patterns] == [
        ("a", (SIGNAL_HIGH_VALUE, SIGNAL_NOT_IN_EMERGENCY, SIGNAL_REPEATED_USE)),
        ("b", (SIGNAL_NOT_IN_EMERGENCY, SIGNAL_REPEATED_USE)),
        ("c", (SIGNAL_REPEATED_USE,)),
    ]


def test_results_sorted_by_agency_code_date_and_input_position():
    awards = [
        award(agency="Beta", justification_code="X", amount="500000", award_date="2024-05-01"),
        award(agency="alpha", justification_code="Y", amount="500000", award_date="2024-01-01"),
        award(agency="alpha", justification_code="X", amount="500000", award_date=None),
        award(agency="alpha", justification_code="X", amount="500000", award_date="2024-03-01"),
        award(agency="alpha", justification_code="X", amount="500000", award_date="2024-03-01"),
        award(agency="Beta", justification_code="X", amount="500000", award_date="2024-01-01"),
    ]
    patterns = detectEmergencyWaiverPatterns(awards)
    assert [
        (p.agency, p.justification_code, p.award_date, p.award_index) for p in patterns
    ] == [
        ("alpha", "X", "2024-03-01", 3),
        ("alpha", "X", "2024-03-01", 4),
        ("alpha", "X", None, 2),
        ("alpha", "Y", "2024-01-01", 1),
        ("Beta", "X", "2024-01-01", 5),
        ("Beta", "X", "2024-05-01", 0),
    ]


def test_input_order_does_not_change_sorted_results():
    awards = [
        award(award_id="a", agency="Dept A", justification_code="X", amount="500000"),
        award(award_id="b", agency="Dept B", justification_code="Y", amount="500000"),
        award(award_id="c", agency="Dept A", justification_code="Y", amount="10"),
        award(award_id="d", agency="Dept A", justification_code="Y", amount="10"),
        award(award_id="e", agency="Dept B", justification_code="Z", amount="1"),
        award(award_id="f", agency="Dept B", justification_code="W", amount="1"),
    ]
    forward = detectEmergencyWaiverPatterns(awards)
    backward = detectEmergencyWaiverPatterns(list(reversed(awards)))
    # Only the recording position differs; every other field is identical.
    without_index = lambda patterns: sorted(
        (p.award_id, p.agency, p.justification_code, p.amount, p.signals) for p in patterns
    )
    assert without_index(forward) == without_index(backward)
    # Dept A: X is 1 of 3 (high value only); Y is 2 of 3 and repeated.
    # Dept B: Y, Z and W are 1 of 3 each, so only the high-value Y appears.
    assert [(p.award_id, p.signals) for p in forward] == [
        ("a", (SIGNAL_HIGH_VALUE,)),
        ("c", (SIGNAL_REPEATED_USE,)),
        ("d", (SIGNAL_REPEATED_USE,)),
        ("b", (SIGNAL_HIGH_VALUE,)),
    ]
    assert sorted(p.award_index for p in forward) == [0, 1, 2, 3]


# --- to_dict and immutability ----------------------------------------------


def test_to_dict_round_trips_all_fields():
    pattern = detectEmergencyWaiverPatterns(
        [award(award_id="a", amount="500000", in_emergency=False, justification_text="Note")]
    )[0]
    assert pattern.to_dict() == {
        "award_index": 0,
        "award_id": "a",
        "agency": "Department of Testing",
        "justification_code": "FAR 6.302-2",
        "justification_text": "Note",
        "amount": "500000.00",
        "award_date": None,
        "in_emergency": False,
        "agency_award_count": 1,
        "agency_award_total": "500000.00",
        "justification_share": "1.0000",
        "signals": [SIGNAL_HIGH_VALUE, SIGNAL_NOT_IN_EMERGENCY, SIGNAL_REPEATED_USE],
    }


def test_pattern_is_frozen():
    pattern = detectEmergencyWaiverPatterns([award(amount="500000")])[0]
    with pytest.raises(Exception):
        pattern.amount = "0"  # type: ignore[misc]


def test_input_is_not_mutated():
    records = [
        award(award_id="a", amount="500000", award_date="2024-01-01"),
        award(award_id="b", amount="1", in_emergency=False),
    ]
    original = copy.deepcopy(records)
    detectEmergencyWaiverPatterns(records)
    assert records == original


def test_repeated_calls_are_deterministic():
    awards = [
        award(award_id="a", amount="500000"),
        award(award_id="b", amount="1", in_emergency=False),
        award(award_id="c", amount="1"),
    ]
    first = detectEmergencyWaiverPatterns(awards)
    second = detectEmergencyWaiverPatterns(copy.deepcopy(awards))
    assert first == second


def test_result_does_not_depend_on_caller_decimal_context():
    awards = [
        award(justification_code="X", amount="500000.005"),
        award(justification_code="Y", amount="1"),
        award(justification_code="Y", amount="1"),
        award(justification_code="Y", amount="1"),
        award(justification_code="Y", amount="1"),
    ]
    default = detectEmergencyWaiverPatterns(awards)
    with localcontext() as context:
        context.prec = 3
        patterns = detectEmergencyWaiverPatterns(awards)
    assert patterns == default
    assert [p.award_index for p in patterns] == [0, 1, 2, 3, 4]
    # 1 of 5 X awards is below 50% and below 3 awards; only high value flags it.
    assert patterns[0].amount == "500000.01"
    assert patterns[0].agency_award_total == "500000.01"
    assert patterns[0].justification_share == "0.2000"
    assert patterns[0].signals == (SIGNAL_HIGH_VALUE,)
    # 4 of 5 Y awards is above 50% and repeated; their total includes the
    # earlier 3-decimal amount only through the rounded group total.
    assert all(p.signals == (SIGNAL_REPEATED_USE,) for p in patterns[1:])
    assert patterns[1].agency_award_count == 4
    assert patterns[1].agency_award_total == "4.00"
    assert patterns[1].justification_share == "0.8000"


def test_share_rounding_is_half_up():
    awards = [award(justification_code="X", amount="500000") for _ in range(3)]
    awards += [award(justification_code=f"O{i}", amount="1") for i in range(5)]
    patterns = detectEmergencyWaiverPatterns(awards)
    assert patterns[0].justification_share == "0.3750"

    awards = [award(justification_code="X", amount="500000") for _ in range(1)]
    awards += [award(justification_code=f"O{i}", amount="1") for i in range(15)]
    # 1/16 = 0.0625 exactly.
    patterns = detectEmergencyWaiverPatterns(awards)
    assert patterns[0].justification_share == "0.0625"

    awards = [award(justification_code="X", amount="500000") for _ in range(1)]
    awards += [award(justification_code=f"O{i}", amount="1") for i in range(31)]
    # 1/32 = 0.03125 rounds half-up to 0.0313.
    patterns = detectEmergencyWaiverPatterns(awards)
    assert patterns[0].justification_share == "0.0313"


# --- thresholds -------------------------------------------------------------


def test_thresholds_instance_is_accepted():
    limits = Thresholds(
        high_value_amount=Decimal("100"),
        repeat_min_awards=2,
        repeat_min_share=Decimal("0.75"),
    )
    awards = [
        award(justification_code="X", amount="100"),
        award(justification_code="X", amount="1"),
        award(justification_code="Y", amount="1"),
    ]
    patterns = detectEmergencyWaiverPatterns(awards, thresholds=limits)
    assert [(p.award_index, p.signals) for p in patterns] == [
        (0, (SIGNAL_HIGH_VALUE, SIGNAL_REPEATED_USE)),
        (1, (SIGNAL_REPEATED_USE,)),
    ]


def test_thresholds_accept_strings_and_ints():
    limits = Thresholds(high_value_amount="100", repeat_min_awards=" 2 ", repeat_min_share="0.5")
    assert limits.high_value_amount == Decimal("100")
    assert limits.repeat_min_awards == 2
    assert limits.repeat_min_share == Decimal("0.5")


def test_partial_threshold_mapping_merges_defaults():
    awards = [
        award(justification_code="X", amount="300000"),
        award(justification_code="X", amount="1"),
        award(justification_code="Y", amount="1"),
    ]
    # repeat_min_awards=10 disables the count rule; the default 50% share
    # still makes the two X awards repeated (2/3) and the default
    # high_value_amount flags the 300000 award.
    patterns = detectEmergencyWaiverPatterns(awards, thresholds={"repeat_min_awards": 10})
    assert [(p.award_index, p.signals) for p in patterns] == [
        (0, (SIGNAL_HIGH_VALUE, SIGNAL_REPEATED_USE)),
        (1, (SIGNAL_REPEATED_USE,)),
    ]


@pytest.mark.parametrize("value", ["-1", -5, Decimal("-0.01")])
def test_negative_high_value_amount_is_rejected(value):
    with pytest.raises(ValueError):
        Thresholds(high_value_amount=value)


@pytest.mark.parametrize("value", [1, 0, -3, "1", "0", "-3", "abc", "", "  ", "2.0"])
def test_out_of_range_or_non_integer_repeat_min_awards_is_rejected(value):
    with pytest.raises(ValueError):
        Thresholds(repeat_min_awards=value)


@pytest.mark.parametrize("value", [True, 2.0, Decimal(3), None])
def test_non_integer_repeat_min_awards_is_rejected(value):
    with pytest.raises(TypeError):
        Thresholds(repeat_min_awards=value)


@pytest.mark.parametrize("value", ["0", 0, "1", 1, "-0.1", "1.5"])
def test_out_of_range_repeat_min_share_is_rejected(value):
    with pytest.raises(ValueError):
        Thresholds(repeat_min_share=value)


@pytest.mark.parametrize("value", ["abc", "", "NaN", "Infinity", True, 1.5, b"1", object()])
def test_invalid_threshold_amount_is_rejected(value):
    with pytest.raises((TypeError, ValueError)):
        Thresholds(high_value_amount=value)


def test_unknown_threshold_keys_are_rejected():
    with pytest.raises(ValueError):
        detectEmergencyWaiverPatterns([], thresholds={"amout": "10"})
    with pytest.raises(ValueError):
        detectEmergencyWaiverPatterns([], thresholds={"high_value": "10"})


@pytest.mark.parametrize("value", ["high_value_amount", 1, [("high_value_amount", 1)]])
def test_thresholds_must_be_mapping_instance_or_none(value):
    with pytest.raises(TypeError):
        detectEmergencyWaiverPatterns([], thresholds=value)


def test_default_thresholds_do_not_allow_share_of_one():
    with pytest.raises(ValueError):
        detectEmergencyWaiverPatterns([], thresholds={"repeat_min_share": "1"})


# --- validation -------------------------------------------------------------


@pytest.mark.parametrize("value", ["not awards", b"x", {"agency": "A"}, 5, None])
def test_awards_must_be_an_iterable_of_mappings(value):
    with pytest.raises(TypeError):
        detectEmergencyWaiverPatterns(value)


def test_non_mapping_award_is_rejected():
    with pytest.raises(TypeError):
        detectEmergencyWaiverPatterns([award(), ("agency", "A")])


def test_non_string_keys_are_rejected():
    with pytest.raises(TypeError):
        detectEmergencyWaiverPatterns([award() | {1: "x"}])


@pytest.mark.parametrize("key", ["agency", "awarding_agency", "department"])
def test_missing_agency_is_rejected(key):
    record = award()
    record.pop("agency")
    record[key] = None
    with pytest.raises(ValueError):
        detectEmergencyWaiverPatterns([record])


def test_blank_agency_or_non_string_agency_is_rejected():
    with pytest.raises(ValueError):
        detectEmergencyWaiverPatterns([award(agency="   ")])
    with pytest.raises(TypeError):
        detectEmergencyWaiverPatterns([award(agency=7)])


@pytest.mark.parametrize("key", ["justification_code", "justification", "authority_code", "code"])
def test_missing_justification_code_is_rejected(key):
    record = award()
    record.pop("justification_code")
    record[key] = None
    with pytest.raises(ValueError):
        detectEmergencyWaiverPatterns([record])


def test_blank_or_bool_justification_code_is_rejected():
    with pytest.raises(ValueError):
        detectEmergencyWaiverPatterns([award(justification_code="   ")])
    with pytest.raises(TypeError):
        detectEmergencyWaiverPatterns([award(justification_code=True)])


def test_integer_justification_code_is_accepted():
    patterns = detectEmergencyWaiverPatterns(
        [award(justification_code=10, amount="500000"), award(justification_code=" 10 ", amount="1")]
    )
    assert len(patterns) == 2
    assert all(p.justification_code in {"10"} for p in patterns)
    assert patterns[0].agency_award_count == 2


@pytest.mark.parametrize("value", [1.5, True, False, b"1", object(), [1]])
def test_invalid_amount_is_rejected(value):
    with pytest.raises((TypeError, ValueError)):
        detectEmergencyWaiverPatterns([award(amount=value)])


@pytest.mark.parametrize("value", ["abc", "NaN", "Infinity", "-Infinity", "$"])
def test_invalid_amount_string_is_rejected(value):
    with pytest.raises(ValueError):
        detectEmergencyWaiverPatterns([award(amount=value)])


@pytest.mark.parametrize("value", [datetime(2024, 1, 1, 12), 20240101, "2024-13-01", "not-a-date"])
def test_invalid_award_date_is_rejected(value):
    with pytest.raises((TypeError, ValueError)):
        detectEmergencyWaiverPatterns([award(award_date=value)])


@pytest.mark.parametrize("value", ["yes", 1, 0, "true"])
def test_in_emergency_must_be_bool(value):
    with pytest.raises(TypeError):
        detectEmergencyWaiverPatterns([award(in_emergency=value)])


def test_justification_text_must_be_string():
    with pytest.raises(TypeError):
        detectEmergencyWaiverPatterns([award(justification_text=5)])


def test_duplicate_award_id_is_rejected():
    with pytest.raises(ValueError):
        detectEmergencyWaiverPatterns(
            [award(award_id="dup"), award(agency="Other", award_id="  dup ")]
        )


def test_award_id_must_be_string_or_int():
    with pytest.raises(TypeError):
        detectEmergencyWaiverPatterns([award(award_id=True)])
    patterns = detectEmergencyWaiverPatterns([award(award_id=7, amount="500000")])
    assert patterns[0].award_id == "7"


def test_duplicate_integer_and_string_award_ids_are_rejected():
    with pytest.raises(ValueError):
        detectEmergencyWaiverPatterns([award(award_id=7), award(award_id="7")])


def test_validation_happens_even_when_no_pattern_would_be_found():
    with pytest.raises(ValueError):
        detectEmergencyWaiverPatterns([award(), award(award_id="x"), award(award_id="x")])
