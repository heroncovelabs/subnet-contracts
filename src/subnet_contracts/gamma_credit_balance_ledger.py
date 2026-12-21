"""Client-side SN76 Gamma and USD credit balance ledger reconciler.

The public entry points are :func:`replay_ledger`, :func:`reconcile_ledger`
and :func:`render_reconciliation_markdown`.

A ledger is an ordered sequence of event mappings.  Each event has an
``event_id``, a ``kind``, a ``currency`` (``"gamma"`` or ``"usd"``), an
``amount`` and, for hold-related kinds, a ``hold_id``:

* ``top_up``  -- credits ``amount`` (> 0) to the available balance.
* ``hold``    -- moves ``amount`` (> 0) from available into a reserved hold
  identified by ``hold_id``; the available balance may not go negative.
* ``settle``  -- closes an open hold, charging ``amount`` (> 0 and no more
  than the held amount) and returning the remainder to available.
* ``reject``  -- closes an open hold at zero cost (``amount`` must be 0),
  returning the full held amount to available.

Amounts may be a :class:`decimal.Decimal`, an ``int`` or a decimal string;
floats and bools are rejected because their value is not exact.  USD amounts
must be whole cents and Gamma amounts whole multiples of ``1e-9``.

Replaying an event whose ``event_id`` was already applied is a no-op when the
event is identical (client retries are common) and a ``ValueError`` when it
differs.  Replay is deterministic: the same events always yield the same
balances.

The Ormas team
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

__all__ = [
    "CURRENCY_QUANTA",
    "EVENT_KINDS",
    "CurrencyBalance",
    "Discrepancy",
    "LedgerEvent",
    "LedgerState",
    "ReconciliationReport",
    "parse_event",
    "reconcile_ledger",
    "render_reconciliation_markdown",
    "replay_ledger",
]

CURRENCY_QUANTA: Mapping[str, Decimal] = {
    "gamma": Decimal("0.000000001"),
    "usd": Decimal("0.01"),
}
EVENT_KINDS = ("top_up", "hold", "settle", "reject")
_HOLD_KINDS = frozenset({"hold", "settle", "reject"})
_REPORTED_FIELDS = ("available", "held")


@dataclass(frozen=True)
class LedgerEvent:
    """A validated ledger event."""

    event_id: str
    kind: str
    currency: str
    amount: Decimal
    hold_id: str | None = None


@dataclass(frozen=True)
class CurrencyBalance:
    """Replayed totals for one currency."""

    currency: str
    topped_up: Decimal
    available: Decimal
    held: Decimal
    settled: Decimal
    open_holds: int
    rejected_holds: int


@dataclass(frozen=True)
class LedgerState:
    """Result of replaying a ledger."""

    balances: Mapping[str, CurrencyBalance]
    applied_events: int
    duplicate_events: int


@dataclass(frozen=True)
class Discrepancy:
    """A mismatch between the replayed ledger and a reported balance."""

    currency: str
    field: str
    expected: Decimal
    reported: Decimal

    @property
    def delta(self) -> Decimal:
        """``reported - expected``."""
        return self.reported - self.expected


@dataclass(frozen=True)
class ReconciliationReport:
    """Replayed state plus every discrepancy against reported balances."""

    state: LedgerState
    discrepancies: tuple[Discrepancy, ...]

    @property
    def ok(self) -> bool:
        return not self.discrepancies


def _require_text(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{label}: must be a string")
    text = value.strip()
    if not text:
        raise ValueError(f"{label}: must be non-empty")
    return text


def _parse_currency(value: Any, label: str) -> str:
    currency = _require_text(value, label).lower()
    if currency not in CURRENCY_QUANTA:
        raise ValueError(f"{label}: unknown currency {currency!r}")
    return currency


def _parse_amount(value: Any, currency: str, label: str) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (Decimal, int, str)):
        raise TypeError(f"{label}: must be a Decimal, int or decimal string")
    if isinstance(value, str):
        try:
            amount = Decimal(value.strip())
        except InvalidOperation:
            raise ValueError(f"{label}: not a valid decimal string") from None
    else:
        amount = Decimal(value)
    if not amount.is_finite():
        raise ValueError(f"{label}: must be finite")
    if amount < 0:
        raise ValueError(f"{label}: must be >= 0")
    quantum = CURRENCY_QUANTA[currency]
    try:
        quantized = amount.quantize(quantum)
    except InvalidOperation:
        raise ValueError(f"{label}: too large to represent exactly") from None
    if quantized != amount:
        raise ValueError(f"{label}: must be a whole multiple of {quantum} {currency}")
    # Fold -0 into +0.
    return quantized.copy_abs()


def parse_event(raw: Mapping[str, Any]) -> LedgerEvent:
    """Validate one event mapping and return a :class:`LedgerEvent`.

    Raises ``TypeError`` or ``ValueError`` describing the first problem.
    """
    if not isinstance(raw, Mapping):
        raise TypeError("event: must be a mapping")
    event_id = _require_text(raw.get("event_id"), "event_id")
    label = f"event {event_id!r}"
    kind = _require_text(raw.get("kind"), f"{label} kind")
    if kind not in EVENT_KINDS:
        raise ValueError(f"{label} kind: unknown kind {kind!r}")
    currency = _parse_currency(raw.get("currency"), f"{label} currency")
    amount = _parse_amount(raw.get("amount"), currency, f"{label} amount")

    hold_id: str | None = None
    if kind in _HOLD_KINDS:
        hold_id = _require_text(raw.get("hold_id"), f"{label} hold_id")
    elif raw.get("hold_id") is not None:
        raise ValueError(f"{label}: top_up must not carry a hold_id")

    if kind == "reject" and amount != 0:
        raise ValueError(f"{label}: reject must have zero cost")
    if kind != "reject" and amount == 0:
        raise ValueError(f"{label}: {kind} amount must be > 0")
    return LedgerEvent(event_id, kind, currency, amount, hold_id)


@dataclass
class _Totals:
    topped_up: Decimal = Decimal(0)
    available: Decimal = Decimal(0)
    held: Decimal = Decimal(0)
    settled: Decimal = Decimal(0)
    rejected_holds: int = 0


def replay_ledger(events: Iterable[Mapping[str, Any]]) -> LedgerState:
    """Replay ``events`` in order and return the resulting balances.

    Both currencies always appear in the result.  Raises ``ValueError`` when an
    event is invalid or inconsistent with the ledger so far (overdrawn hold,
    unknown or closed hold, currency mismatch, overcharge, conflicting
    duplicate ``event_id``).
    """
    if isinstance(events, (str, bytes, Mapping)):
        raise TypeError("events: must be an iterable of event mappings")
    totals = {currency: _Totals() for currency in CURRENCY_QUANTA}
    seen: dict[str, LedgerEvent] = {}
    open_holds: dict[str, LedgerEvent] = {}
    closed_holds: set[str] = set()
    applied = duplicates = 0

    for raw in events:
        event = parse_event(raw)
        previous = seen.get(event.event_id)
        if previous is not None:
            if previous != event:
                raise ValueError(
                    f"event {event.event_id!r}: conflicts with an earlier event of the same id"
                )
            duplicates += 1
            continue

        label = f"event {event.event_id!r}"
        bucket = totals[event.currency]
        if event.kind == "top_up":
            bucket.topped_up += event.amount
            bucket.available += event.amount
        elif event.kind == "hold":
            assert event.hold_id is not None
            if event.hold_id in open_holds or event.hold_id in closed_holds:
                raise ValueError(f"{label}: hold {event.hold_id!r} already exists")
            if event.amount > bucket.available:
                raise ValueError(
                    f"{label}: hold of {event.amount} exceeds available "
                    f"{bucket.available} {event.currency}"
                )
            bucket.available -= event.amount
            bucket.held += event.amount
            open_holds[event.hold_id] = event
        else:
            assert event.hold_id is not None
            hold = open_holds.get(event.hold_id)
            if hold is None:
                state = "closed" if event.hold_id in closed_holds else "unknown"
                raise ValueError(f"{label}: hold {event.hold_id!r} is {state}")
            if hold.currency != event.currency:
                raise ValueError(
                    f"{label}: currency {event.currency} does not match hold "
                    f"currency {hold.currency}"
                )
            if event.amount > hold.amount:
                raise ValueError(
                    f"{label}: charge {event.amount} exceeds held {hold.amount} "
                    f"{event.currency}"
                )
            bucket.held -= hold.amount
            bucket.available += hold.amount - event.amount
            bucket.settled += event.amount
            if event.kind == "reject":
                bucket.rejected_holds += 1
            del open_holds[event.hold_id]
            closed_holds.add(event.hold_id)

        seen[event.event_id] = event
        applied += 1

    balances = {
        currency: CurrencyBalance(
            currency=currency,
            topped_up=bucket.topped_up.quantize(CURRENCY_QUANTA[currency]),
            available=bucket.available.quantize(CURRENCY_QUANTA[currency]),
            held=bucket.held.quantize(CURRENCY_QUANTA[currency]),
            settled=bucket.settled.quantize(CURRENCY_QUANTA[currency]),
            open_holds=sum(1 for h in open_holds.values() if h.currency == currency),
            rejected_holds=bucket.rejected_holds,
        )
        for currency, bucket in totals.items()
    }
    return LedgerState(balances, applied, duplicates)


def reconcile_ledger(
    events: Iterable[Mapping[str, Any]],
    reported: Mapping[str, Mapping[str, Any]],
) -> ReconciliationReport:
    """Replay ``events`` and compare against ``reported`` balances.

    ``reported`` maps a currency to a mapping with ``available`` and/or
    ``held`` amounts, e.g. ``{"usd": {"available": "12.50", "held": "0"}}``.
    Currencies or fields absent from ``reported`` are not compared.
    Discrepancies are ordered by currency, then field.
    """
    if not isinstance(reported, Mapping):
        raise TypeError("reported: must be a mapping of currency to balances")
    state = replay_ledger(events)

    parsed: dict[str, dict[str, Decimal]] = {}
    for raw_currency, fields in reported.items():
        currency = _parse_currency(raw_currency, "reported currency")
        if currency in parsed:
            raise ValueError(f"reported: duplicate currency {currency!r}")
        if not isinstance(fields, Mapping):
            raise TypeError(f"reported {currency}: must be a mapping")
        unknown = sorted(str(name) for name in fields if name not in _REPORTED_FIELDS)
        if unknown:
            raise ValueError(f"reported {currency}: unknown fields {unknown}")
        parsed[currency] = {
            name: _parse_amount(value, currency, f"reported {currency} {name}")
            for name, value in fields.items()
        }

    discrepancies = []
    for currency in sorted(parsed):
        balance = state.balances[currency]
        for name in _REPORTED_FIELDS:
            if name not in parsed[currency]:
                continue
            expected: Decimal = getattr(balance, name)
            observed = parsed[currency][name]
            if observed != expected:
                discrepancies.append(Discrepancy(currency, name, expected, observed))
    return ReconciliationReport(state, tuple(discrepancies))


def render_reconciliation_markdown(report: ReconciliationReport) -> str:
    """Render a deterministic Markdown summary of ``report``."""
    lines = [
        "# SN76 credit balance reconciliation",
        "",
        f"Status: {'reconciled' if report.ok else 'mismatch'}",
        f"Applied events: {report.state.applied_events}; "
        f"duplicates skipped: {report.state.duplicate_events}",
        "",
        "| Currency | Topped up | Available | Held | Settled | Open holds | Rejected holds |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for currency in sorted(report.state.balances):
        b = report.state.balances[currency]
        lines.append(
            f"| {currency} | {b.topped_up:f} | {b.available:f} | {b.held:f} | {b.settled:f} "
            f"| {b.open_holds} | {b.rejected_holds} |"
        )
    if report.discrepancies:
        lines += ["", "## Discrepancies", ""]
        for d in report.discrepancies:
            lines.append(
                f"- {d.currency} {d.field}: expected {d.expected:f}, "
                f"reported {d.reported:f} (delta {d.delta:f})"
            )
    lines += ["", "The Ormas team", ""]
    return "\n".join(lines)
