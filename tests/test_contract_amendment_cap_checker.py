"""Deterministic tests for the contract amendment cap checker.

Fixtures are synthetic public amendment records; no individuals are named or scored.
"""
from __future__ import annotations

import ast
import copy
import dataclasses
import json
import sys
from datetime import date, datetime
from decimal import Decimal, localcontext
from pathlib import Path
from types import MappingProxyType

import pytest

from subnet_contracts.sunlight.contract_amendment_cap_checker import (
    CAP_COUNT,
    CAP_VALUE,
    CAPS,
    AmendmentCapFinding,
    checkContractAmendmentCap,
    summarize_contract_amendments,
)


def _amendment(contract_id="C-1", amount="100", **extra):
    record = {"contract_id": contract_id, "amount": amount}
    record.update(extra)
    return record


def _ids(findings):
    return [finding.contract_id for finding in findings]


# ---------------------------------------------------------------------------
# Module constants and the finding dataclass
# ---------------------------------------------------------------------------


def test_cap_constants():
    assert CAP_COUNT == "count"
    assert CAP_VALUE == "value"
    assert CAPS == ("count", "value")


def test_finding_is_frozen_and_compares_by_value():
    finding = AmendmentCapFinding(
        contract_id="C-1",
        amendment_count=3,
        cumulative_amount="300.00",
        cap_count=2,
        cap_value="250.00",
        exceeded=True,
        exceeded_caps=("count", "value"),
        count_excess=1,
        value_excess="50.00",
    )
    assert finding == dataclasses.replace(finding)
    assert hash(finding) == hash(dataclasses.replace(finding))
    with pytest.raises(dataclasses.FrozenInstanceError):
        finding.amendment_count = 4  # type: ignore[misc]


def test_finding_to_dict_and_json_compatibility():
    finding = AmendmentCapFinding("C-1", 3, "300.00", 2, "250.00", True, ("count", "value"), 1, "50.00")
    assert finding.to_dict() == {
        "contract_id": "C-1",
        "amendment_count": 3,
        "cumulative_amount": "300.00",
        "cap_count": 2,
        "cap_value": "250.00",
        "exceeded": True,
        "exceeded_caps": ["count", "value"],
        "count_excess": 1,
        "value_excess": "50.00",
    }
    assert json.loads(json.dumps(finding.to_dict())) == finding.to_dict()


def test_finding_field_defaults():
    finding = AmendmentCapFinding("C-1", 1, "1.00", None, "0.00", True, ("value",))
    assert finding.count_excess is None
    assert finding.value_excess is None


# ---------------------------------------------------------------------------
# Happy paths
# ---------------------------------------------------------------------------


def test_contracts_within_cap_are_not_flagged():
    amendments = [
        _amendment("C-1", "100"),
        _amendment("C-1", "100"),
        _amendment("C-2", "50"),
    ]
    assert checkContractAmendmentCap(amendments, {"max_count": 2, "max_value": "500"}) == ()
    assert checkContractAmendmentCap([], {"max_count": 1}) == ()


def test_count_cap_breach_returns_finding():
    amendments = [
        _amendment("C-1", "10", amendment_id="A-1"),
        _amendment("C-1", "20", amendment_id="A-2"),
        _amendment("C-1", "30", amendment_id="A-3"),
    ]
    findings = checkContractAmendmentCap(amendments, {"max_count": 2})
    assert findings == (
        AmendmentCapFinding(
            contract_id="C-1",
            amendment_count=3,
            cumulative_amount="60.00",
            cap_count=2,
            cap_value=None,
            exceeded=True,
            exceeded_caps=("count",),
            count_excess=1,
            value_excess=None,
        ),
    )


def test_value_cap_breach_returns_finding():
    amendments = [
        _amendment("PW-2026-07", "40,000", amendment_id="A-1"),
        _amendment("PW-2026-07", "60,000", amendment_id="A-2"),
    ]
    # 40,000 + 60,000 = 100,000, which passes the 90,000 cap by 10,000.
    findings = checkContractAmendmentCap(amendments, {"max_value": "90,000.00"})
    assert findings == (
        AmendmentCapFinding(
            contract_id="PW-2026-07",
            amendment_count=2,
            cumulative_amount="100000.00",
            cap_count=None,
            cap_value="90000.00",
            exceeded=True,
            exceeded_caps=("value",),
            count_excess=None,
            value_excess="10000.00",
        ),
    )


def test_both_caps_breached_reports_both_in_canonical_order():
    amendments = [_amendment("C-1", "100"), _amendment("C-1", "100"), _amendment("C-1", "100")]
    finding = checkContractAmendmentCap(amendments, {"max_value": "250", "max_count": 2})[0]
    assert finding.exceeded_caps == ("count", "value")
    assert finding.count_excess == 1
    assert finding.value_excess == "50.00"


def test_only_offending_contracts_are_reported_and_sorted_by_contract_id():
    amendments = [
        _amendment("C-3", "100"),
        _amendment("C-3", "100"),
        _amendment("C-3", "100"),
        _amendment("C-1", "100"),
        _amendment("C-2", "50"),
        _amendment("C-2", "50"),
        _amendment("C-1", "100"),
        _amendment("C-1", "100"),
    ]
    # C-1 and C-3 each carry three amendments (over the cap of two); C-2
    # carries exactly two and is within the cap.
    findings = checkContractAmendmentCap(amendments, {"max_count": 2})
    assert _ids(findings) == ["C-1", "C-3"]
    assert [f.amendment_count for f in findings] == [3, 3]


# ---------------------------------------------------------------------------
# Boundary semantics: the cap is the maximum allowed, exceeded strictly
# ---------------------------------------------------------------------------


def test_count_at_cap_is_allowed_and_one_more_is_flagged():
    at_cap = [_amendment("C-1", "1") for _ in range(3)]
    assert checkContractAmendmentCap(at_cap, {"max_count": 3}) == ()
    over = [_amendment("C-1", "1") for _ in range(4)]
    finding = checkContractAmendmentCap(over, {"max_count": 3})[0]
    assert finding.amendment_count == 4
    assert finding.count_excess == 1


def test_value_at_cap_is_allowed_and_one_cent_more_is_flagged():
    exactly = [_amendment("C-1", "60"), _amendment("C-1", "40")]
    assert checkContractAmendmentCap(exactly, {"max_value": "100.00"}) == ()
    over = [_amendment("C-1", "60"), _amendment("C-1", "40.01")]
    finding = checkContractAmendmentCap(over, {"max_value": "100.00"})[0]
    assert finding.cumulative_amount == "100.01"
    assert finding.value_excess == "0.01"


def test_zero_value_cap_allows_only_a_zero_total():
    assert checkContractAmendmentCap([_amendment("C-1", "0")], {"max_value": 0}) == ()
    flagged = checkContractAmendmentCap([_amendment("C-1", "0.01")], {"max_value": 0})[0]
    assert flagged.exceeded_caps == ("value",)
    assert flagged.value_excess == "0.01"


def test_zero_count_cap_flags_any_recorded_amendment():
    # A zero count cap admits no amendments at all: even a zero-dollar
    # amendment is a recorded amendment and passes the cap.
    flagged = checkContractAmendmentCap([_amendment("C-1", "0")], {"max_count": 0})[0]
    assert flagged.exceeded_caps == ("count",)
    assert flagged.count_excess == 1


def test_zero_amount_amendments_count_toward_count_cap_but_not_value():
    amendments = [_amendment("C-1", "0"), _amendment("C-1", "0")]
    assert checkContractAmendmentCap(amendments, {"max_value": 0}) == ()
    finding = checkContractAmendmentCap(amendments, {"max_count": 1})[0]
    assert finding.amendment_count == 2
    assert finding.cumulative_amount == "0.00"


# ---------------------------------------------------------------------------
# Cumulative accumulation across the batch
# ---------------------------------------------------------------------------


def test_small_amendments_accumulate_past_the_value_cap():
    amendments = [_amendment("C-1", "30") for _ in range(3)]
    # 3 x 30 = 90 stays under the 100 cap...
    assert checkContractAmendmentCap(amendments, {"max_value": "100"}) == ()
    # ...and a fourth amendment (120) passes it even though no single
    # amendment reaches the cap on its own.
    amendments.append(_amendment("C-1", "30"))
    finding = checkContractAmendmentCap(amendments, {"max_value": "100"})[0]
    assert finding.cumulative_amount == "120.00"
    assert finding.value_excess == "20.00"


def test_each_contract_has_its_own_cumulative_total():
    amendments = [
        _amendment("C-1", "60"),
        _amendment("C-2", "60"),
        _amendment("C-1", "60"),
        _amendment("C-2", "60"),
    ]
    # Each contract sums to 120; the batch as a whole sums to 240.  A cap of
    # 120 flags neither contract, so the totals are kept per contract.
    assert checkContractAmendmentCap(amendments, {"max_value": "120"}) == ()
    assert _ids(checkContractAmendmentCap(amendments, {"max_value": "119.99"})) == ["C-1", "C-2"]


def test_deductive_amendments_lower_the_cumulative_total():
    amendments = [
        _amendment("C-1", "150,000"),
        _amendment("C-1", "(60,000.00)"),
        _amendment("C-1", "-20000"),
    ]
    assert checkContractAmendmentCap(amendments, {"max_value": "80,000"}) == ()
    finding = checkContractAmendmentCap(amendments, {"max_value": "50,000"})[0]
    assert finding.cumulative_amount == "70000.00"
    assert finding.value_excess == "20000.00"


def test_deduction_brings_contract_back_within_the_cap():
    amendments = [_amendment("C-1", "150"), _amendment("C-1", "-50"), _amendment("C-1", "-10")]
    # 150 - 50 - 10 = 90, under the 100 cap; the cap applies to the cumulative
    # total of the whole batch, not to intermediate running totals.
    assert checkContractAmendmentCap(amendments, {"max_value": "100"}) == ()


def test_net_negative_cumulative_total_is_within_a_non_negative_cap():
    amendments = [_amendment("C-1", "-100"), _amendment("C-1", "20")]
    assert checkContractAmendmentCap(amendments, {"max_value": "0"}) == ()
    finding = checkContractAmendmentCap(amendments, {"max_count": 1})[0]
    assert finding.cumulative_amount == "-80.00"


def test_count_cap_counts_deductive_amendments_too():
    amendments = [_amendment("C-1", "100"), _amendment("C-1", "-100"), _amendment("C-1", "-1")]
    finding = checkContractAmendmentCap(amendments, {"max_count": 2})[0]
    assert finding.amendment_count == 3
    assert finding.exceeded_caps == ("count",)


# ---------------------------------------------------------------------------
# Amount parsing and exact arithmetic
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("amount", ["100", "$100.00", "1,000", 25000, Decimal("100.25"), " 100 "])
def test_amounts_accept_int_decimal_and_strings(amount):
    findings = checkContractAmendmentCap([_amendment("C-1", amount)], {"max_value": "0"})
    assert len(findings) == 1


def test_accounting_negative_and_dollar_comma_strings_parse_exactly():
    amendments = [
        _amendment("C-1", "$1,000.00"),
        _amendment("C-1", "(250.50)"),
    ]
    finding = checkContractAmendmentCap(amendments, {"max_value": "0"})[0]
    assert finding.cumulative_amount == "749.50"


def test_cumulative_amount_is_quantized_to_cents_half_up():
    # 0.005 + 0.005 = 0.010 exactly; 0.005 alone renders 0.01 half-up, and a
    # single 0.015 renders 0.02 half-up rather than bankers' rounding.
    amendments = [_amendment("C-1", "0.005"), _amendment("C-1", "0.005")]
    findings = checkContractAmendmentCap(amendments, {"max_count": 1})
    assert findings[0].cumulative_amount == "0.01"
    half_up = checkContractAmendmentCap([_amendment("C-1", "0.015")], {"max_count": 0})
    assert half_up[0].cumulative_amount == "0.02"


def test_sub_cent_amounts_keep_exact_comparison_against_cap():
    # 0.004 + 0.004 = 0.008, which is above a 0.007 cap even though both
    # round to 0.00 cents for reporting.
    amendments = [_amendment("C-1", "0.004"), _amendment("C-1", "0.004")]
    findings = checkContractAmendmentCap(amendments, {"max_value": "0.007"})
    assert len(findings) == 1
    assert findings[0].cumulative_amount == "0.01"
    assert findings[0].value_excess == "0.00"


def test_fractional_cap_boundary_is_compared_exactly():
    amendments = [_amendment("C-1", "100.00")]
    assert checkContractAmendmentCap(amendments, {"max_value": "100.000"}) == ()
    assert len(checkContractAmendmentCap(amendments, {"max_value": "99.9999"})) == 1


def test_huge_amounts_are_exact():
    huge = "1" + "0" * 40
    amendments = [_amendment("C-1", huge), _amendment("C-1", "1")]
    findings = checkContractAmendmentCap(amendments, {"max_value": huge})
    assert findings[0].cap_value == huge + ".00"
    assert findings[0].cumulative_amount == huge[:-1] + "1.00"
    assert findings[0].value_excess == "1.00"


def test_result_does_not_depend_on_caller_decimal_context():
    amendments = [_amendment("C-1", "1.25"), _amendment("C-1", "2.75")]
    with localcontext() as ctx:
        ctx.prec = 2
        findings = checkContractAmendmentCap(amendments, {"max_value": "3.00"})
    assert findings[0].cumulative_amount == "4.00"
    assert findings[0].value_excess == "1.00"


# ---------------------------------------------------------------------------
# Input forms, ordering metadata and immutability
# ---------------------------------------------------------------------------


def test_contract_id_alias_and_integer_identifiers_are_accepted():
    findings = checkContractAmendmentCap([{"contract": 7, "amount": "1"}], {"max_value": "0"})
    assert findings[0].contract_id == "7"


def test_contract_ids_are_whitespace_normalized_for_grouping():
    amendments = [_amendment(" C-1 ", "60"), _amendment("C-1", "60")]
    finding = checkContractAmendmentCap(amendments, {"max_value": "100"})[0]
    assert finding.contract_id == "C-1"
    assert finding.amendment_count == 2


def test_amount_and_id_aliases_are_accepted():
    amendments = [
        {"contract_id": "C-1", "id": "A-1", "amendment_amount": "60"},
        {"contract_id": "C-1", "amendment_id": "A-2", "value": "60"},
    ]
    finding = checkContractAmendmentCap(amendments, {"max_value": "100"})[0]
    assert finding.cumulative_amount == "120.00"


def test_order_metadata_is_validated_and_ignored_for_totals():
    amendments = [
        _amendment("C-1", "60", amendment_number=2, effective_date="2026-02-01"),
        _amendment("C-1", "60", sequence=1, date=date(2026, 1, 1)),
    ]
    finding = checkContractAmendmentCap(amendments, {"max_value": "100"})[0]
    assert finding.cumulative_amount == "120.00"


def test_mapping_proxy_and_tuple_inputs_are_accepted():
    amendments = (
        MappingProxyType({"contract_id": "C-1", "amount": "60"}),
        MappingProxyType({"contract_id": "C-1", "amount": "60"}),
    )
    assert _ids(checkContractAmendmentCap(amendments, {"max_value": "100"})) == ["C-1"]


def test_generator_input_is_accepted():
    amendments = (_amendment("C-1", "60") for _ in range(2))
    assert _ids(checkContractAmendmentCap(amendments, {"max_value": "100"})) == ["C-1"]


def test_inputs_are_not_mutated_and_results_repeat():
    amendments = [
        _amendment("C-1", "60", amendment_id="A-1"),
        _amendment("C-1", "60", amendment_id="A-2"),
    ]
    cap = {"max_count": 1, "max_value": "100"}
    snapshot = copy.deepcopy(amendments)
    cap_snapshot = copy.deepcopy(cap)
    first = checkContractAmendmentCap(amendments, cap)
    second = checkContractAmendmentCap(amendments, cap)
    assert amendments == snapshot
    assert cap == cap_snapshot
    assert first == second


def test_result_is_independent_of_contract_input_order():
    amendments = [
        _amendment("C-2", "60"),
        _amendment("C-1", "60"),
        _amendment("C-2", "60"),
        _amendment("C-1", "60"),
    ]
    forward = checkContractAmendmentCap(amendments, {"max_value": "100"})
    backward = checkContractAmendmentCap(list(reversed(amendments)), {"max_value": "100"})
    assert _ids(forward) == ["C-1", "C-2"]
    assert forward == tuple(sorted(backward, key=lambda finding: finding.contract_id))


# ---------------------------------------------------------------------------
# Cap forms
# ---------------------------------------------------------------------------


def test_count_cap_alias_is_accepted():
    amendments = [_amendment("C-1", "1") for _ in range(2)]
    assert checkContractAmendmentCap(amendments, {"max_amendments": 2}) == ()
    assert checkContractAmendmentCap(amendments, {"max_amendments": 1})[0].count_excess == 1


@pytest.mark.parametrize("alias", ["max_amount", "max_value_amount"])
def test_value_cap_aliases_are_accepted(alias):
    amendments = [_amendment("C-1", "60"), _amendment("C-1", "60")]
    assert _ids(checkContractAmendmentCap(amendments, {alias: "100"})) == ["C-1"]


def test_cap_none_disables_that_limit():
    amendments = [_amendment("C-1", "60"), _amendment("C-1", "60")]
    value_only = checkContractAmendmentCap(amendments, {"max_count": None, "max_value": "100"})
    assert value_only[0].exceeded_caps == ("value",)
    count_only = checkContractAmendmentCap(amendments, {"max_count": 1, "max_value": None})
    assert count_only[0].exceeded_caps == ("count",)


def test_cap_value_is_echoed_as_cents_string():
    finding = checkContractAmendmentCap([_amendment("C-1", "1")], {"max_value": "0.5"})[0]
    assert finding.cap_value == "0.50"
    assert finding.value_excess == "0.50"


@pytest.mark.parametrize(
    "cap",
    [{}, {"max_count": None}, {"max_value": None}, {"max_count": None, "max_value": None}],
)
def test_cap_requires_at_least_one_limit(cap):
    with pytest.raises(ValueError, match="at least one"):
        checkContractAmendmentCap([], cap)


# ---------------------------------------------------------------------------
# summarize_contract_amendments
# ---------------------------------------------------------------------------


def test_summary_groups_totals_and_orders_amendments():
    amendments = [
        _amendment("C-2", "10", amendment_id="A-1"),
        _amendment("C-1", "30", amendment_id="A-3", amendment_number=2, effective_date="2026-02-01"),
        _amendment("C-1", "20", amendment_id="A-2", amendment_number=1, effective_date="2026-01-01"),
        _amendment("C-1", "5", amendment_id="A-4"),
    ]
    summary = summarize_contract_amendments(amendments)
    assert list(summary) == ["C-1", "C-2"]
    assert summary["C-1"]["amendment_count"] == 3
    assert summary["C-1"]["cumulative_amount"] == "55.00"
    assert [item["amendment_id"] for item in summary["C-1"]["amendments"]] == ["A-2", "A-3", "A-4"]
    assert summary["C-1"]["amendments"][0] == {
        "amendment_id": "A-2",
        "amendment_number": 1,
        "effective_date": "2026-01-01",
        "amount": "20.00",
    }
    assert summary["C-2"]["cumulative_amount"] == "10.00"


def test_summary_matches_the_totals_used_by_the_checker():
    amendments = [_amendment("C-1", "60"), _amendment("C-1", "60")]
    summary = summarize_contract_amendments(amendments)
    finding = checkContractAmendmentCap(amendments, {"max_value": "100"})[0]
    assert summary["C-1"]["cumulative_amount"] == finding.cumulative_amount
    assert summary["C-1"]["amendment_count"] == finding.amendment_count


def test_summary_of_empty_input_is_empty():
    assert summarize_contract_amendments([]) == {}


def test_summary_breaks_ties_on_effective_date_then_input_order():
    amendments = [
        _amendment("C-1", "1", amendment_id="late", amendment_number=1, effective_date="2026-03-01"),
        _amendment("C-1", "2", amendment_id="early", amendment_number=1, effective_date="2026-01-01"),
        _amendment("C-1", "3", amendment_id="first-unnumbered"),
        _amendment("C-1", "4", amendment_id="second-unnumbered"),
    ]
    summary = summarize_contract_amendments(amendments)
    assert [item["amendment_id"] for item in summary["C-1"]["amendments"]] == [
        "early",
        "late",
        "first-unnumbered",
        "second-unnumbered",
    ]
    # Ordering is presentation only: the cumulative total is the same.
    assert summary["C-1"]["cumulative_amount"] == "10.00"


def test_summary_records_missing_order_metadata_as_none():
    summary = summarize_contract_amendments([_amendment("C-1", "5", amendment_id="A-1")])
    assert summary["C-1"]["amendments"] == [
        {
            "amendment_id": "A-1",
            "amendment_number": None,
            "effective_date": None,
            "amount": "5.00",
        }
    ]


def test_summary_is_json_serializable():
    summary = summarize_contract_amendments(
        [_amendment("C-1", "5", amendment_id="A-1", amendment_number=1, effective_date="2026-01-01")]
    )
    assert json.loads(json.dumps(summary)) == summary


def test_summary_rejects_malformed_input_like_the_checker():
    with pytest.raises(TypeError, match="amendments"):
        summarize_contract_amendments("not-a-list")
    with pytest.raises(ValueError, match="amount"):
        summarize_contract_amendments([{"contract_id": "C-1"}])
    with pytest.raises(ValueError, match="duplicate amendment_id"):
        summarize_contract_amendments(
            [
                {"contract_id": "C-1", "amendment_id": "A-1", "amount": "1"},
                {"contract_id": "C-1", "amendment_id": "A-1", "amount": "1"},
            ]
        )


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "amendments",
    [{"contract_id": "C-1", "amount": "1"}, "amendments", b"x", 5, None],
)
def test_rejects_non_iterable_amendments(amendments):
    with pytest.raises(TypeError, match="amendments"):
        checkContractAmendmentCap(amendments, {"max_count": 1})


@pytest.mark.parametrize(
    "entry",
    [["C-1", "10"], "C-1", None, (("contract_id", "C-1"), ("amount", "1"))],
)
def test_rejects_non_mapping_entries(entry):
    with pytest.raises(TypeError, match=r"amendments\[0\]"):
        checkContractAmendmentCap([entry, _amendment("C-1", "1")], {"max_count": 1})


def test_error_names_the_offending_amendment_index():
    with pytest.raises(TypeError, match=r"amendments\[2\]\.amount"):
        checkContractAmendmentCap(
            [_amendment("C-1", "1"), _amendment("C-1", "2"), _amendment("C-1", ["3"])],
            {"max_count": 1},
        )


def test_rejects_non_string_keys():
    with pytest.raises(TypeError, match="keys"):
        checkContractAmendmentCap([{1: "C-1", "amount": "1"}], {"max_count": 1})


@pytest.mark.parametrize("value", [1.5, True, False, None, ["10"], b"10", object()])
def test_rejects_unsupported_amount_types(value):
    record = {"contract_id": "C-1", "amount": value}
    with pytest.raises((TypeError, ValueError), match="amount"):
        checkContractAmendmentCap([record], {"max_count": 1})


@pytest.mark.parametrize(
    "value",
    ["abc", "", "   ", "nan", "NaN", "Infinity", "-Infinity", "(abc)", "1e" + "9" * 21],
)
def test_rejects_invalid_amount_strings(value):
    with pytest.raises(ValueError, match="amount"):
        checkContractAmendmentCap([{"contract_id": "C-1", "amount": value}], {"max_count": 1})


def test_rejects_amendment_without_amount():
    with pytest.raises(ValueError, match="amount"):
        checkContractAmendmentCap([{"contract_id": "C-1"}], {"max_count": 1})
    with pytest.raises(ValueError, match="amount"):
        checkContractAmendmentCap([{"contract_id": "C-1", "amount": None}], {"max_count": 1})


@pytest.mark.parametrize(
    "record",
    [{"amount": "1"}, {"contract_id": None, "amount": "1"}, {"contract_id": "  ", "amount": "1"}],
)
def test_rejects_missing_or_blank_contract_id(record):
    with pytest.raises((TypeError, ValueError), match="contract"):
        checkContractAmendmentCap([record], {"max_count": 1})


@pytest.mark.parametrize("value", [True, 1.5, ["C-1"], object()])
def test_rejects_bad_contract_id_types(value):
    with pytest.raises(TypeError, match="contract_id"):
        checkContractAmendmentCap([{"contract_id": value, "amount": "1"}], {"max_count": 1})


def test_rejects_contract_id_with_control_characters():
    with pytest.raises(ValueError, match="control"):
        checkContractAmendmentCap([{"contract_id": "C\u00001", "amount": "1"}], {"max_count": 1})


def test_rejects_duplicate_amendment_ids():
    amendments = [
        {"contract_id": "C-1", "amendment_id": "A-1", "amount": "1"},
        {"contract_id": "C-2", "amendment_id": "A-1", "amount": "1"},
    ]
    with pytest.raises(ValueError, match="duplicate amendment_id"):
        checkContractAmendmentCap(amendments, {"max_count": 1})


def test_anonymous_amendments_never_collide():
    amendments = [_amendment("C-1", "1"), _amendment("C-1", "1")]
    assert checkContractAmendmentCap(amendments, {"max_count": 5}) == ()


def test_integer_and_aliased_amendment_ids_are_accepted():
    amendments = [
        {"contract_id": "C-1", "amendment_id": 1, "amount": "1"},
        {"contract_id": "C-1", "id": 2, "amount": "1"},
    ]
    assert checkContractAmendmentCap(amendments, {"max_count": 5}) == ()


@pytest.mark.parametrize("field", ["amendment_id", "id"])
@pytest.mark.parametrize("value", [True, 1.5, ["A-1"], object()])
def test_rejects_bad_amendment_ids(field, value):
    record = {"contract_id": "C-1", field: value, "amount": "1"}
    with pytest.raises(TypeError, match=field):
        checkContractAmendmentCap([record], {"max_count": 1})


def test_rejects_blank_amendment_id():
    record = {"contract_id": "C-1", "amendment_id": "  ", "amount": "1"}
    with pytest.raises(ValueError, match="amendment_id"):
        checkContractAmendmentCap([record], {"max_count": 1})


@pytest.mark.parametrize("value", [1.5, True, "1", ["1"]])
def test_rejects_non_integer_amendment_numbers(value):
    with pytest.raises(TypeError, match="amendment_number"):
        checkContractAmendmentCap(
            [_amendment("C-1", "1", amendment_number=value)], {"max_count": 1}
        )


@pytest.mark.parametrize("value", [0, -1])
def test_rejects_out_of_range_amendment_numbers(value):
    with pytest.raises(ValueError, match="at least 1"):
        checkContractAmendmentCap(
            [_amendment("C-1", "1", amendment_number=value)], {"max_count": 1}
        )


def test_rejects_bad_effective_dates():
    with pytest.raises(TypeError, match="effective_date"):
        checkContractAmendmentCap([_amendment("C-1", "1", effective_date=5)], {"max_count": 1})
    with pytest.raises(TypeError, match="effective_date"):
        checkContractAmendmentCap(
            [_amendment("C-1", "1", effective_date=datetime(2026, 1, 1, 12, 0))], {"max_count": 1}
        )
    with pytest.raises(ValueError, match="YYYY-MM-DD"):
        checkContractAmendmentCap([_amendment("C-1", "1", effective_date="2026-2-1")], {"max_count": 1})


@pytest.mark.parametrize(
    "cap",
    [
        "max_count=1",
        5,
        ["max_count"],
        AmendmentCapFinding("C", 1, "1.00", None, "0.00", True, ("value",)),
    ],
)
def test_rejects_non_mapping_cap(cap):
    with pytest.raises(TypeError, match="cap"):
        checkContractAmendmentCap([], cap)


def test_rejects_non_string_cap_keys():
    with pytest.raises(TypeError, match="keys"):
        checkContractAmendmentCap([], {1: 1})


def test_rejects_unknown_cap_key():
    with pytest.raises(ValueError, match="unknown key"):
        checkContractAmendmentCap([], {"max_count": 1, "cap": 2})


@pytest.mark.parametrize("value", [1.5, True, "2", [2]])
def test_rejects_non_integer_count_caps(value):
    with pytest.raises(TypeError, match="max_count"):
        checkContractAmendmentCap([], {"max_count": value})


def test_rejects_negative_count_cap():
    with pytest.raises(ValueError, match="negative"):
        checkContractAmendmentCap([], {"max_count": -1})


@pytest.mark.parametrize("value", [1.5, True, ["100"], b"100", "abc", "", "nan", "Infinity"])
def test_rejects_bad_value_caps(value):
    with pytest.raises((TypeError, ValueError), match="max_value"):
        checkContractAmendmentCap([], {"max_value": value})


@pytest.mark.parametrize("value", [-1, "-0.01", "(1)", Decimal("-0.0001")])
def test_rejects_negative_value_cap(value):
    with pytest.raises(ValueError, match="negative"):
        checkContractAmendmentCap([], {"max_value": value})


def test_cap_with_count_alias_zero_is_accepted_as_a_limit():
    finding = checkContractAmendmentCap([_amendment("C-1", "1")], {"max_amendments": 0})[0]
    assert finding.exceeded_caps == ("count",)


# ---------------------------------------------------------------------------
# Packaging conventions
# ---------------------------------------------------------------------------


def test_module_exports_are_locked():
    import subnet_contracts.sunlight.contract_amendment_cap_checker as module

    assert module.__all__ == [
        "CAP_COUNT",
        "CAP_VALUE",
        "CAPS",
        "AmendmentCapFinding",
        "checkContractAmendmentCap",
        "summarize_contract_amendments",
    ]
    assert module.AmendmentCapFinding is AmendmentCapFinding
    assert module.checkContractAmendmentCap is checkContractAmendmentCap
    assert module.summarize_contract_amendments is summarize_contract_amendments


def test_camel_case_entry_points_live_in_the_expected_module():
    assert checkContractAmendmentCap.__module__ == (
        "subnet_contracts.sunlight.contract_amendment_cap_checker"
    )
    assert AmendmentCapFinding.__module__ == (
        "subnet_contracts.sunlight.contract_amendment_cap_checker"
    )


def test_module_uses_only_the_standard_library():
    source = Path(checkContractAmendmentCap.__code__.co_filename).resolve()
    tree = ast.parse(source.read_text(encoding="utf-8"))
    modules = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module.split(".")[0])
    assert modules <= set(sys.stdlib_module_names) | {"__future__"}
