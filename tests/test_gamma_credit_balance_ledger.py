"""Deterministic tests for the SN76 Gamma and USD credit balance ledger."""

from decimal import Decimal

import pytest

from subnet_contracts.gamma_credit_balance_ledger import (
    CurrencyBalance,
    Discrepancy,
    parse_event,
    reconcile_ledger,
    render_reconciliation_markdown,
    replay_ledger,
)


def top_up(event_id, amount, currency="usd"):
    return {"event_id": event_id, "kind": "top_up", "currency": currency, "amount": amount}


def hold(event_id, hold_id, amount, currency="usd"):
    return {
        "event_id": event_id,
        "kind": "hold",
        "currency": currency,
        "amount": amount,
        "hold_id": hold_id,
    }


def settle(event_id, hold_id, amount, currency="usd"):
    return {
        "event_id": event_id,
        "kind": "settle",
        "currency": currency,
        "amount": amount,
        "hold_id": hold_id,
    }


def reject(event_id, hold_id, currency="usd", amount="0"):
    return {
        "event_id": event_id,
        "kind": "reject",
        "currency": currency,
        "amount": amount,
        "hold_id": hold_id,
    }


MIXED_LEDGER = [
    top_up("e1", "50.00"),
    top_up("e2", "2.5", currency="gamma"),
    hold("e3", "public-repo-review", "10.00"),
    settle("e4", "public-repo-review", "7.25"),
    hold("e5", "private-repo-review", "1.000000001", currency="gamma"),
    reject("e6", "private-repo-review", currency="gamma"),
    hold("e7", "graded-run", "5.00"),
]


# --- replay --------------------------------------------------------------


def test_empty_ledger_has_zero_balances_for_both_currencies():
    state = replay_ledger([])

    assert set(state.balances) == {"gamma", "usd"}
    assert state.balances["usd"] == CurrencyBalance(
        "usd", Decimal("0.00"), Decimal("0.00"), Decimal("0.00"), Decimal("0.00"), 0, 0
    )
    assert str(state.balances["gamma"].available) == "0E-9"
    assert state.applied_events == 0
    assert state.duplicate_events == 0


def test_mixed_ledger_balances():
    state = replay_ledger(MIXED_LEDGER)

    assert state.balances["usd"] == CurrencyBalance(
        currency="usd",
        topped_up=Decimal("50.00"),
        available=Decimal("37.75"),
        held=Decimal("5.00"),
        settled=Decimal("7.25"),
        open_holds=1,
        rejected_holds=0,
    )
    assert state.balances["gamma"] == CurrencyBalance(
        currency="gamma",
        topped_up=Decimal("2.5"),
        available=Decimal("2.5"),
        held=Decimal("0"),
        settled=Decimal("0"),
        open_holds=0,
        rejected_holds=1,
    )
    assert state.applied_events == 7


def test_settle_full_hold_returns_nothing():
    state = replay_ledger([top_up("a", 10), hold("b", "h", 10), settle("c", "h", 10)])

    usd = state.balances["usd"]
    assert (usd.available, usd.held, usd.settled) == (Decimal("0"), Decimal("0"), Decimal("10"))


def test_balance_identity_holds():
    usd = replay_ledger(MIXED_LEDGER).balances["usd"]

    assert usd.available + usd.held + usd.settled == usd.topped_up


def test_replay_is_deterministic():
    assert replay_ledger(MIXED_LEDGER) == replay_ledger(list(MIXED_LEDGER))


def test_identical_duplicate_event_is_skipped():
    events = [top_up("a", "5.00"), top_up("a", "5"), hold("b", "h", "1"), hold("b", "h", "1")]

    state = replay_ledger(events)

    assert state.balances["usd"].available == Decimal("4.00")
    assert state.applied_events == 2
    assert state.duplicate_events == 2


def test_conflicting_duplicate_event_is_rejected():
    with pytest.raises(ValueError, match="conflicts"):
        replay_ledger([top_up("a", "5.00"), top_up("a", "6.00")])


def test_accepts_generator_and_normalises_text_fields():
    events = (e for e in [top_up(" a ", "1.00", currency=" USD ")])

    state = replay_ledger(events)

    assert state.balances["usd"].available == Decimal("1.00")


# --- ledger consistency errors -----------------------------------------------


def test_hold_cannot_exceed_available():
    with pytest.raises(ValueError, match="exceeds available"):
        replay_ledger([top_up("a", "1.00"), hold("b", "h", "1.01")])


def test_hold_cannot_spend_other_currency():
    with pytest.raises(ValueError, match="exceeds available"):
        replay_ledger([top_up("a", "5", currency="gamma"), hold("b", "h", "1")])


def test_hold_id_cannot_be_reused():
    events = [top_up("a", 5), hold("b", "h", 1), settle("c", "h", 1), hold("d", "h", 1)]
    with pytest.raises(ValueError, match="already exists"):
        replay_ledger(events)


def test_settle_unknown_hold():
    with pytest.raises(ValueError, match="unknown"):
        replay_ledger([settle("a", "missing", 1)])


def test_settle_closed_hold():
    events = [top_up("a", 5), hold("b", "h", 1), reject("c", "h"), settle("d", "h", 1)]
    with pytest.raises(ValueError, match="closed"):
        replay_ledger(events)


def test_settle_cannot_exceed_hold():
    with pytest.raises(ValueError, match="exceeds held"):
        replay_ledger([top_up("a", 5), hold("b", "h", 1), settle("c", "h", "1.01")])


def test_settle_currency_must_match_hold():
    events = [top_up("a", 5), hold("b", "h", 1), settle("c", "h", 1, currency="gamma")]
    with pytest.raises(ValueError, match="does not match"):
        replay_ledger(events)


@pytest.mark.parametrize("events", ["top_up", b"x", {"event_id": "a"}, None, 5])
def test_events_must_be_iterable_of_mappings(events):
    with pytest.raises(TypeError):
        replay_ledger(events)


# --- event validation ---------------------------------------------------------


def test_parse_event_returns_normalised_event():
    event = parse_event(hold(" e ", " h ", "1.5", currency="Gamma"))

    assert event.event_id == "e"
    assert event.hold_id == "h"
    assert event.currency == "gamma"
    assert event.amount == Decimal("1.5")
    assert event.amount.as_tuple().exponent == -9


@pytest.mark.parametrize(
    ("raw", "exc", "message"),
    [
        ([], TypeError, "mapping"),
        ({"kind": "top_up", "currency": "usd", "amount": 1}, TypeError, "event_id"),
        (top_up("   ", 1), ValueError, "non-empty"),
        ({**top_up("a", 1), "kind": "refund"}, ValueError, "unknown kind"),
        (top_up("a", 1, currency="eur"), ValueError, "unknown currency"),
        (top_up("a", 1, currency=5), TypeError, "currency"),
        (top_up("a", 1.5), TypeError, "Decimal, int or decimal string"),
        (top_up("a", True), TypeError, "Decimal, int or decimal string"),
        (top_up("a", None), TypeError, "Decimal, int or decimal string"),
        (top_up("a", "abc"), ValueError, "not a valid decimal"),
        (top_up("a", "NaN"), ValueError, "finite"),
        (top_up("a", Decimal("Infinity")), ValueError, "finite"),
        (top_up("a", "-1.00"), ValueError, ">= 0"),
        (top_up("a", "0.001"), ValueError, "whole multiple of 0.01"),
        (top_up("a", "0.0000000001", currency="gamma"), ValueError, "whole multiple"),
        (top_up("a", "1e40"), ValueError, "too large"),
        (top_up("a", 0), ValueError, "must be > 0"),
        (hold("a", "h", 0), ValueError, "must be > 0"),
        (settle("a", "h", "0.00"), ValueError, "must be > 0"),
        (reject("a", "h", amount="0.01"), ValueError, "zero cost"),
        ({**top_up("a", 1), "hold_id": "h"}, ValueError, "must not carry a hold_id"),
        ({**hold("a", "h", 1), "hold_id": None}, TypeError, "hold_id"),
        (hold("a", "", 1), ValueError, "hold_id"),
    ],
)
def test_parse_event_rejects_invalid_input(raw, exc, message):
    with pytest.raises(exc, match=message):
        parse_event(raw)


def test_negative_zero_reject_is_folded_to_zero():
    event = parse_event(reject("a", "h", amount="-0"))

    assert event.amount == 0
    assert not event.amount.is_signed()


# --- reconciliation -----------------------------------------------------------


def test_reconcile_matching_report_is_ok():
    report = reconcile_ledger(
        MIXED_LEDGER,
        {"usd": {"available": "37.75", "held": "5"}, "gamma": {"available": "2.5"}},
    )

    assert report.ok
    assert report.discrepancies == ()


def test_reconcile_reports_sorted_discrepancies_with_delta():
    report = reconcile_ledger(
        MIXED_LEDGER,
        {"usd": {"held": "0.00", "available": "42.75"}, "GAMMA": {"held": "1.000000001"}},
    )

    assert not report.ok
    assert report.discrepancies == (
        Discrepancy("gamma", "held", Decimal("0"), Decimal("1.000000001")),
        Discrepancy("usd", "available", Decimal("37.75"), Decimal("42.75")),
        Discrepancy("usd", "held", Decimal("5.00"), Decimal("0.00")),
    )
    assert report.discrepancies[1].delta == Decimal("5.00")
    assert report.discrepancies[2].delta == Decimal("-5.00")


def test_reconcile_with_empty_report_compares_nothing():
    assert reconcile_ledger(MIXED_LEDGER, {}).ok


@pytest.mark.parametrize(
    ("reported", "exc", "message"),
    [
        ([], TypeError, "mapping of currency"),
        ({"usd": "37.75"}, TypeError, "must be a mapping"),
        ({"eur": {"available": "1"}}, ValueError, "unknown currency"),
        ({"usd": {"settled": "1"}}, ValueError, "unknown fields"),
        ({"usd": {"available": 1.0}}, TypeError, "Decimal, int or decimal string"),
        ({"usd": {"available": "-1"}}, ValueError, ">= 0"),
        ({"usd": {}, "USD": {}}, ValueError, "duplicate currency"),
    ],
)
def test_reconcile_rejects_invalid_report(reported, exc, message):
    with pytest.raises(exc, match=message):
        reconcile_ledger(MIXED_LEDGER, reported)


# --- rendering -------------------------------------------------------------------


def test_render_markdown_for_mismatch():
    report = reconcile_ledger(MIXED_LEDGER, {"usd": {"available": "40.00"}})

    text = render_reconciliation_markdown(report)

    assert text == (
        "# SN76 credit balance reconciliation\n"
        "\n"
        "Status: mismatch\n"
        "Applied events: 7; duplicates skipped: 0\n"
        "\n"
        "| Currency | Topped up | Available | Held | Settled | Open holds | Rejected holds |\n"
        "| --- | --- | --- | --- | --- | --- | --- |\n"
        "| gamma | 2.500000000 | 2.500000000 | 0.000000000 | 0.000000000 | 0 | 1 |\n"
        "| usd | 50.00 | 37.75 | 5.00 | 7.25 | 1 | 0 |\n"
        "\n"
        "## Discrepancies\n"
        "\n"
        "- usd available: expected 37.75, reported 40.00 (delta 2.25)\n"
        "\n"
        "The Ormas team\n"
    )


def test_render_markdown_for_reconciled_report_has_no_discrepancy_section():
    text = render_reconciliation_markdown(reconcile_ledger([], {}))

    assert "Status: reconciled" in text
    assert "Discrepancies" not in text
    assert text.endswith("The Ormas team\n")
