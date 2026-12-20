"""Check contract amendments against a cumulative amendment cap.

The public entry points are :class:`AmendmentCapFinding` and
:func:`checkContractAmendmentCap`.  Public bodies routinely cap how far a
contract may be amended: at most a fixed number of amendments, or amendments
whose cumulative value stays within a fixed dollar amount.  The checker walks
a batch of public amendment records, groups them by contract, accumulates the
amendment count and the amendment value for each contract, and reports every
contract whose cumulative total exceeds a cap.

The checker measures the recorded figures only.  It reports objective,
rule-based findings and makes no judgement about the jurisdiction, the
vendor or any official.

Amendments
----------
``amendments`` is an iterable (not a mapping, string or bytes) of mappings,
each describing one recorded amendment:

``contract_id`` (required, non-empty string)
    Identifier of the contract the amendment modifies, for example
    ``"PW-2026-07"``.  Amendments sharing a ``contract_id`` are accumulated
    into one contract total.  Alias: ``contract``.
``amount`` (required)
    Signed value of the amendment.  May be an ``int``,
    :class:`~decimal.Decimal` or string such as ``"1250000"``,
    ``"$1,250,000.00"`` or ``"(5,000.00)"`` (accounting negative).  Floats and
    booleans are rejected because their representation is inexact.  A
    deductive (negative) amendment lowers the contract's cumulative total,
    exactly as a de-obligation lowers a contract value.  Aliases:
    ``amendment_amount``, ``value``.
``amendment_id`` (optional, string or integer identifier)
    Identifier of the amendment itself.  Must be unique across the batch when
    supplied; amendments without one are allowed and never collide.  Alias:
    ``id``.

The optional keys ``amendment_number`` (alias ``sequence``) and
``effective_date`` (alias ``date``) describe when the amendment was made.
They do not change the cumulative total and are validated when supplied; they
are recorded per contract through :func:`summarize_contract_amendments`.

The cap
-------
``cap`` is a mapping with ``max_count``, ``max_value``, or both:

``max_count``
    Non-negative integer: the largest cumulative number of amendments a
    contract may receive without being flagged.  ``None`` or omitted disables
    the count cap.  Alias: ``max_amendments``.
``max_value``
    Non-negative amount (``int``, :class:`~decimal.Decimal` or decimal
    string): the largest cumulative amendment value a contract may reach
    without being flagged.  ``None`` or omitted disables the value cap.
    Aliases: ``max_amount``, ``max_value_amount``.

At least one cap must be set; a cap with neither is rejected.  A contract is
flagged when its cumulative amendment count is **strictly greater than**
``max_count`` or its cumulative amendment value is **strictly greater than**
``max_value``.  A contract sitting exactly on a cap is within the cap and is
not flagged.  Each contract is judged on its cumulative total over the whole
batch, so a run of small amendments that together pass the cap is flagged.

Findings
--------
Each :class:`AmendmentCapFinding` carries:

``contract_id``
    The contract identifier.
``amendment_count``
    Cumulative number of amendments recorded for the contract.
``cumulative_amount``
    Cumulative value of those amendments as a decimal string quantized to
    cents (rounded half-up).
``cap_count`` / ``cap_value``
    The caps that were applied (the count cap as an ``int`` or ``None``; the
    value cap as a cents decimal string or ``None``).
``exceeded``
    ``True`` when at least one applicable cap is exceeded.
``exceeded_caps``
    Tuple naming every breached cap: ``"count"``, ``"value"``, or both, in
    that canonical order.
``count_excess`` / ``value_excess``
    How far the contract passes each breached cap: the count excess as an
    ``int`` and the value excess as a cents decimal string.  ``None`` for a
    cap that is disabled or not breached.

Findings are returned as a tuple sorted by ``contract_id`` so identical
inputs always give identical output regardless of input order; contracts
within every cap are omitted, so an empty tuple means every contract is
within the cap.  Inputs are never mutated.  Malformed input raises
:class:`TypeError` (wrong type) or :class:`ValueError` (invalid value, missing
required field, duplicate ``amendment_id``, a cap with no limit set).  Only
the Python standard library is used, and all arithmetic is exact
:class:`~decimal.Decimal` carried out in a local context.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from decimal import (
    MAX_EMAX,
    MAX_PREC,
    MIN_EMIN,
    ROUND_HALF_UP,
    Context,
    Decimal,
    Inexact,
    InvalidOperation,
    Overflow,
    localcontext,
)
from typing import Any

__all__ = [
    "CAP_COUNT",
    "CAP_VALUE",
    "CAPS",
    "AmendmentCapFinding",
    "checkContractAmendmentCap",
    "summarize_contract_amendments",
]

CAP_COUNT = "count"
CAP_VALUE = "value"
CAPS: tuple[str, ...] = (CAP_COUNT, CAP_VALUE)

_CENTS = Decimal("0.01")
_ZERO = Decimal(0)

# Accumulating amendment values must be exact even for large, mixed-scale
# amounts; unexpected rounding is an error rather than a silently wrong total.
_EXACT_CONTEXT = Context(
    prec=MAX_PREC,
    Emax=MAX_EMAX,
    Emin=MIN_EMIN,
    traps=[Inexact, InvalidOperation, Overflow],
)
# Reporting quantizes money to cents with half-up rounding; inputs may carry
# finer sub-cent precision, so inexact rounding is expected here.
_REPORT_CONTEXT = Context(
    prec=MAX_PREC,
    Emax=MAX_EMAX,
    Emin=MIN_EMIN,
    traps=[InvalidOperation, Overflow],
)

_CONTRACT_ID_FIELDS = ("contract_id", "contract")
_AMENDMENT_ID_FIELDS = ("amendment_id", "id")
_AMOUNT_FIELDS = ("amount", "amendment_amount", "value")
_COUNT_CAP_FIELDS = ("max_count", "max_amendments")
_VALUE_CAP_FIELDS = ("max_value", "max_amount", "max_value_amount")
_NUMBER_FIELDS = ("amendment_number", "sequence")
_DATE_FIELDS = ("effective_date", "date")


@dataclass(frozen=True)
class AmendmentCapFinding:
    """One contract whose cumulative amendments exceed an amendment cap.

    See the module docstring for the meaning of each field.  A finding is
    only produced for a contract that breaches at least one cap, so
    ``exceeded`` is always ``True`` and ``exceeded_caps`` is never empty;
    both are carried for callers that pass findings around as plain data.
    """

    contract_id: str
    amendment_count: int
    cumulative_amount: str
    cap_count: int | None
    cap_value: str | None
    exceeded: bool
    exceeded_caps: tuple[str, ...]
    count_excess: int | None = None
    value_excess: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "contract_id": self.contract_id,
            "amendment_count": self.amendment_count,
            "cumulative_amount": self.cumulative_amount,
            "cap_count": self.cap_count,
            "cap_value": self.cap_value,
            "exceeded": self.exceeded,
            "exceeded_caps": list(self.exceeded_caps),
            "count_excess": self.count_excess,
            "value_excess": self.value_excess,
        }


def _clean_identifier(value: Any, label: str) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise TypeError(f"{label}: must be a string or integer identifier")
    text = str(value).strip()
    if not text:
        raise ValueError(f"{label}: must not be blank")
    if any(ord(char) < 0x20 or ord(char) == 0x7F for char in text):
        raise ValueError(f"{label}: must not contain control characters")
    return text


def _parse_amount(value: Any, label: str) -> Decimal:
    """Parse an exact money amount; floats and booleans are rejected."""

    if isinstance(value, bool) or isinstance(value, float):
        raise TypeError(
            f"{label}: must be an int, Decimal or string, got {type(value).__name__}"
        )
    if isinstance(value, int):
        amount = Decimal(value)
    elif isinstance(value, Decimal):
        amount = value
    elif isinstance(value, str):
        text = value.strip().replace(",", "").replace("$", "")
        text = "".join(text.split())
        if not text:
            raise ValueError(f"{label}: is not a valid amount: {value!r}")
        negative = False
        if text.startswith("(") and text.endswith(")"):
            negative = True
            text = text[1:-1]
        # Parsing a noisy string (for example "1" * 30) can round under the
        # caller's context; the exact context keeps string amounts literal.
        with localcontext(_EXACT_CONTEXT):
            try:
                amount = Decimal(text)
                if negative:
                    amount = -amount
            except InvalidOperation:
                raise ValueError(f"{label}: is not a valid amount: {value!r}") from None
    else:
        raise TypeError(
            f"{label}: must be an int, Decimal or string, got {type(value).__name__}"
        )
    if not amount.is_finite():
        raise ValueError(f"{label}: must be finite: {value!r}")
    return _ZERO if amount == 0 else amount


def _count(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{label}: must be an int")
    if value < 0:
        raise ValueError(f"{label}: must not be negative")
    return value


def _money(amount: Decimal) -> str:
    with localcontext(_REPORT_CONTEXT):
        return str(amount.quantize(_CENTS, rounding=ROUND_HALF_UP))


def _first_present(
    mapping: Mapping[str, Any], fields: tuple[str, ...]
) -> tuple[str | None, Any]:
    for name in fields:
        if name in mapping:
            return name, mapping[name]
    return None, None


def _parse_date(value: Any, label: str) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        raise TypeError(f"{label}: must be a date or YYYY-MM-DD string, not a datetime")
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value.strip())
        except ValueError:
            raise ValueError(f"{label}: is not a valid YYYY-MM-DD date: {value!r}") from None
    raise TypeError(
        f"{label}: must be a date or YYYY-MM-DD string, got {type(value).__name__}"
    )


def _parse_position(value: Any, label: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{label}: must be an integer")
    if value < 1:
        raise ValueError(f"{label}: must be at least 1")
    return value


def _parse_amendment(raw: Any, index: int, seen_ids: set[str]) -> dict[str, Any]:
    where = f"amendments[{index}]"
    if not isinstance(raw, Mapping):
        raise TypeError(f"{where}: must be a mapping, got {type(raw).__name__}")
    for key in raw:
        if not isinstance(key, str):
            raise TypeError(f"{where}: keys must be strings, got {type(key).__name__}")

    contract_field, contract_value = _first_present(raw, _CONTRACT_ID_FIELDS)
    if contract_field is None or contract_value is None:
        raise ValueError(f"{where}: must include 'contract_id'")
    contract_id = _clean_identifier(contract_value, f"{where}.{contract_field}")

    amount_field = next((name for name in _AMOUNT_FIELDS if name in raw), None)
    if amount_field is None or raw[amount_field] is None:
        raise ValueError(f"{where}: must include 'amount'")
    amount = _parse_amount(raw[amount_field], f"{where}.{amount_field}")

    id_field, id_value = _first_present(raw, _AMENDMENT_ID_FIELDS)
    amendment_id = (
        None
        if id_field is None or id_value is None
        else _clean_identifier(id_value, f"{where}.{id_field}")
    )
    if amendment_id is not None:
        if amendment_id in seen_ids:
            raise ValueError(f"{where}: duplicate amendment_id {amendment_id!r}")
        seen_ids.add(amendment_id)

    number_field, number_value = _first_present(raw, _NUMBER_FIELDS)
    number = (
        None
        if number_field is None
        else _parse_position(number_value, f"{where}.{number_field}")
    )
    date_field, date_value = _first_present(raw, _DATE_FIELDS)
    effective_date = (
        None
        if date_field is None
        else _parse_date(date_value, f"{where}.{date_field}")
    )
    return {
        "contract_id": contract_id,
        "amendment_id": amendment_id,
        "amount": amount,
        "amendment_number": number,
        "effective_date": effective_date,
    }


def _parse_cap(cap: Any) -> tuple[int | None, Decimal | None]:
    """Return ``(max_count, max_value)`` from a cap mapping."""

    if not isinstance(cap, Mapping):
        raise TypeError("cap: must be a mapping with max_count and/or max_value")
    for key in cap:
        if not isinstance(key, str):
            raise TypeError(f"cap: keys must be strings, got {type(key).__name__}")
    known = frozenset(_COUNT_CAP_FIELDS) | frozenset(_VALUE_CAP_FIELDS)
    unknown = sorted(key for key in cap if key not in known)
    if unknown:
        raise ValueError(f"cap: unknown key {unknown[0]!r}")

    count_field, count_value = _first_present(cap, _COUNT_CAP_FIELDS)
    max_count = None if count_value is None else _count(count_value, f"cap.{count_field}")

    value_field, value_value = _first_present(cap, _VALUE_CAP_FIELDS)
    max_value = None if value_value is None else _parse_amount(value_value, f"cap.{value_field}")
    if max_value is not None and max_value < 0:
        raise ValueError(f"cap.{value_field}: must not be negative")

    if max_count is None and max_value is None:
        raise ValueError("cap: must set at least one of max_count or max_value")
    return max_count, max_value


def _collect(amendments: Any) -> dict[str, list[dict[str, Any]]]:
    if isinstance(amendments, (Mapping, str, bytes, bytearray)):
        raise TypeError("amendments: must be an iterable of amendment mappings")
    if not isinstance(amendments, Iterable):
        raise TypeError("amendments: must be an iterable of amendment mappings")
    seen_ids: set[str] = set()
    grouped: dict[str, list[dict[str, Any]]] = {}
    for index, raw in enumerate(amendments):
        amendment = _parse_amendment(raw, index, seen_ids)
        grouped.setdefault(amendment["contract_id"], []).append(amendment)
    return grouped


def _totals(amendments: list[dict[str, Any]]) -> tuple[int, Decimal]:
    with localcontext(_EXACT_CONTEXT):
        cumulative = _ZERO
        for amendment in amendments:
            cumulative = cumulative + amendment["amount"]
    return len(amendments), cumulative


def checkContractAmendmentCap(
    amendments: Iterable[Mapping[str, Any]],
    cap: Mapping[str, Any],
) -> tuple[AmendmentCapFinding, ...]:
    """Flag contracts whose cumulative amendments exceed ``cap``.

    ``amendments`` is an iterable of amendment mappings (see the module
    docstring) grouped by ``contract_id``; the input is never mutated.
    ``cap`` is a mapping with ``max_count`` (non-negative integer),
    ``max_value`` (non-negative amount), or both.

    Returns a tuple of :class:`AmendmentCapFinding`, one per contract whose
    cumulative amendment count or cumulative amendment value strictly exceeds
    an applicable cap, sorted by ``contract_id``.  Contracts within every cap
    are omitted, so an empty tuple means every contract is within the cap.
    Raises :class:`TypeError` or :class:`ValueError` for malformed input, a
    duplicate ``amendment_id`` and a cap with no limit set.
    """
    max_count, max_value = _parse_cap(cap)
    grouped = _collect(amendments)

    findings: list[AmendmentCapFinding] = []
    for contract_id in sorted(grouped):
        count, cumulative = _totals(grouped[contract_id])
        exceeded_caps: list[str] = []
        count_excess: int | None = None
        value_excess: str | None = None
        if max_count is not None and count > max_count:
            exceeded_caps.append(CAP_COUNT)
            count_excess = count - max_count
        if max_value is not None and cumulative > max_value:
            exceeded_caps.append(CAP_VALUE)
            value_excess = _money(cumulative - max_value)
        if not exceeded_caps:
            continue
        findings.append(
            AmendmentCapFinding(
                contract_id=contract_id,
                amendment_count=count,
                cumulative_amount=_money(cumulative),
                cap_count=max_count,
                cap_value=None if max_value is None else _money(max_value),
                exceeded=True,
                exceeded_caps=tuple(exceeded_caps),
                count_excess=count_excess,
                value_excess=value_excess,
            )
        )
    return tuple(findings)


def summarize_contract_amendments(
    amendments: Iterable[Mapping[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Return the cumulative amendment totals for every contract in ``amendments``.

    ``amendments`` is an iterable of amendment mappings as accepted by
    :func:`checkContractAmendmentCap`.  Returns a dictionary keyed by
    ``contract_id`` in sorted order, each value a JSON-friendly dictionary
    with ``contract_id``, ``amendment_count``, ``cumulative_amount`` (a cents
    decimal string) and ``amendments`` -- a list of the contract's amendments
    sorted by ``(amendment_number, effective_date, input order)``, each with
    ``amendment_id``, ``amendment_number``, ``effective_date`` (ISO string or
    ``None``) and ``amount`` (a cents decimal string).  The checker uses the
    same totals to apply the cap.
    """
    grouped = _collect(amendments)
    summary: dict[str, dict[str, Any]] = {}
    for contract_id in sorted(grouped):
        items = grouped[contract_id]
        count, cumulative = _totals(items)
        ordered = sorted(
            items,
            key=lambda item: (
                item["amendment_number"] is None,
                item["amendment_number"] if item["amendment_number"] is not None else 0,
                item["effective_date"] is None,
                item["effective_date"] or date.min,
            ),
        )
        summary[contract_id] = {
            "contract_id": contract_id,
            "amendment_count": count,
            "cumulative_amount": _money(cumulative),
            "amendments": [
                {
                    "amendment_id": item["amendment_id"],
                    "amendment_number": item["amendment_number"],
                    "effective_date": (
                        None
                        if item["effective_date"] is None
                        else item["effective_date"].isoformat()
                    ),
                    "amount": _money(item["amount"]),
                }
                for item in ordered
            ],
        }
    return summary
