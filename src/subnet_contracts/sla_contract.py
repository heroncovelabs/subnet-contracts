"""Deterministic SLA compliance evaluation for subnet service metrics.

The public entry point is ``evaluate_sla_compliance(metrics, contract)``.
It compares four canonical metrics with contract targets, optionally selects a
credit tier for compliant service, and optionally selects a penalty tier for
non-compliant service.  The implementation uses only the Python standard
library and :class:`decimal.Decimal`; it never performs arithmetic on binary
floats.

Inputs
------
``metrics`` must be a :class:`collections.abc.Mapping` containing all of these
keys (unrelated extra keys are ignored):

``uptime_pct``
    Service uptime as a percentage in the inclusive range 0..100.
``p95_latency_ms``
    95th-percentile latency in milliseconds; must be nonnegative.
``error_rate``
    Failed-request fraction in the inclusive range 0..1 (not a percentage).
``throughput_rpm``
    Requests per minute; must be nonnegative.

``contract`` must also be a mapping.  Targets are read from
``contract["targets"]`` when that key is present; that value must then be a
mapping containing all four canonical target keys.  If ``targets`` is absent,
the four target values are read directly from the contract's top-level keys.
The selected source is used exclusively (there is no per-key fallback or
merging), and extra keys in it are ignored.  Unknown contract top-level keys
are ignored for forward compatibility.

Metric and target values may be :class:`~decimal.Decimal`, ``int`` (but not
``bool``), finite ``float``, or a string accepted by ``Decimal``.  Conversion
uses ``Decimal(str(value))``; in particular, floats are converted through
their decimal string rather than their exact binary value.  Non-finite
Decimals/floats, malformed strings, booleans, and values of any other type are
rejected.  Targets obey the same range restrictions as their corresponding
metrics.  Missing required values raise ``ValueError``; wrong container or
value types raise ``TypeError``; invalid values raise ``ValueError``.

Comparisons and result
----------------------
Comparisons are inclusive:

======================  ==========  ============================
Metric                  Comparator  Requirement
======================  ==========  ============================
``uptime_pct``          ``>=``      actual must be at least target
``p95_latency_ms``      ``<=``      actual must be at most target
``error_rate``          ``<=``      actual must be at most target
``throughput_rpm``      ``>=``      actual must be at least target
======================  ==========  ============================

The return value is a JSON-serializable dict with exactly these keys, in this
order: ``compliant``, ``checks``, ``violations``, ``credit_tier``,
``credit_amount``, ``penalty_tier``, ``penalty_amount``.

``compliant`` is true exactly when all four checks pass.  ``checks`` is a dict
in canonical metric order (``uptime_pct``, ``p95_latency_ms``,
``error_rate``, ``throughput_rpm``); each value has exactly ``actual``,
``target``, ``comparator``, and ``passed``.  Actual and target values are
canonical decimal strings and ``passed`` is a bool.  ``violations`` lists the
failed canonical metric names in canonical order.  ``credit_tier`` and
``penalty_tier`` are the selected names or ``None``; their amounts are
canonical decimal strings (``"0"`` when no tier is selected).

Canonical decimal strings use fixed-point notation, never exponent notation.
Fractional trailing zeros are removed, a decimal point left without a
fraction is removed, and every zero (including negative zero) is rendered as
``"0"``.  Thus ``100.0`` becomes ``"100"``, ``0.010`` becomes ``"0.01"``, and
``1E+3`` becomes ``"1000"``.

Credit tiers
------------
``contract["credit_tiers"]`` is an optional sequence of mappings.  A credit
tier mapping has exactly these recognized keys:

``name`` (required)
    Nonempty string.
``amount`` (required)
    Finite, nonnegative Decimal-compatible value.
``min_exceeded`` (optional, default ``0``)
    Integer (not ``bool``) greater than or equal to zero.

"Exceeded" means strictly better than target: uptime above target, latency
below target, error rate below target, or throughput above target.  A tier is
eligible only when all four checks pass and the number of exceeded metrics is
at least ``min_exceeded``.  Among eligible tiers, the one with the greatest
``min_exceeded`` is selected.  Duplicate credit thresholds are rejected
eagerly, so this choice cannot be tied; a tie encountered defensively is a
``ValueError``.  Credit is unused on noncompliance: ``credit_tier`` is
``None`` and ``credit_amount`` is ``"0"``.

Penalty tiers
-------------
``contract["penalty_tiers"]`` is an optional sequence of mappings.  A penalty
tier mapping has exactly these recognized keys:

``name`` (required)
    Nonempty string.
``amount`` (required)
    Finite, nonnegative Decimal-compatible value.
``min_violations`` (required)
    Integer (not ``bool``) in the inclusive range 1..4.
``max_violations`` (optional, default ``4``)
    Integer (not ``bool``) in the inclusive range
    ``min_violations..4``.

A tier is eligible when ``min_violations <= len(violations) <=
max_violations``.  Penalty ranges must not overlap: every range is checked
against every other range during eager schedule validation, and an overlap is
a ``ValueError`` because a violation count could otherwise match multiple
tiers.  As a defensive check, if multiple tiers are nevertheless eligible for
the actual violation count, evaluation raises ``ValueError`` rather than
picking one arbitrarily.  If no tier is eligible, ``penalty_tier`` is ``None``
and ``penalty_amount`` is ``"0"``.  Penalty is unused on compliance:
``penalty_tier`` is ``None`` and ``penalty_amount`` is ``"0"``.

Schedule validation
-------------------
Both schedules are validated completely on every call, even when one side is
unused.  Unknown keys in a tier definition are rejected.  Tier names must be
unique across the two schedules.  Duplicate credit ``min_exceeded`` values and
overlapping penalty ranges are rejected.  A schedule must be a sequence (for
example ``list`` or ``tuple``), not a mapping, string, set, or ``None``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Final

__all__ = ["evaluate_sla_compliance"]


_METRIC_SPECS: Final[tuple[tuple[str, str], ...]] = (
    ("uptime_pct", ">="),
    ("p95_latency_ms", "<="),
    ("error_rate", "<="),
    ("throughput_rpm", ">="),
)
_METRIC_NAMES: Final[tuple[str, ...]] = tuple(name for name, _ in _METRIC_SPECS)

_ZERO: Final[Decimal] = Decimal(0)
_ONE: Final[Decimal] = Decimal(1)
_HUNDRED: Final[Decimal] = Decimal(100)

_CREDIT_KEYS: Final[frozenset[str]] = frozenset({"name", "amount", "min_exceeded"})
_PENALTY_KEYS: Final[frozenset[str]] = frozenset(
    {"name", "amount", "min_violations", "max_violations"}
)
_MISSING: Final[object] = object()


@dataclass(frozen=True)
class _CreditTier:
    name: str
    amount: Decimal
    min_exceeded: int


@dataclass(frozen=True)
class _PenaltyTier:
    name: str
    amount: Decimal
    min_violations: int
    max_violations: int


def _canonical_decimal(value: Decimal) -> str:
    """Render a finite Decimal in deterministic, fixed-point notation."""
    if value.is_zero():
        return "0"
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text


def _as_decimal(value: object, label: str) -> Decimal:
    """Convert a supported value to a finite Decimal without float arithmetic."""
    if isinstance(value, bool):
        raise TypeError(f"{label} must be Decimal-compatible, not bool")

    if isinstance(value, (Decimal, int, float, str)):
        try:
            converted = Decimal(str(value))
        except (InvalidOperation, ValueError):
            raise ValueError(f"{label} is not a valid decimal value: {value!r}") from None
    else:
        raise TypeError(
            f"{label} must be Decimal, int, float, or numeric string; "
            f"got {type(value).__name__}"
        )

    if not converted.is_finite():
        raise ValueError(f"{label} must be finite: {value!r}")
    return converted


def _validate_metric_range(name: str, value: Decimal, label: str) -> None:
    if name == "uptime_pct":
        if value < _ZERO or value > _HUNDRED:
            raise ValueError(f"{label} for uptime_pct must be in [0, 100]")
    elif name == "error_rate":
        if value < _ZERO or value > _ONE:
            raise ValueError(f"{label} for error_rate must be in [0, 1]")
    elif value < _ZERO:
        raise ValueError(f"{label} for {name} must be nonnegative")


def _metric_values(
    metrics: Mapping[str, object],
) -> dict[str, Decimal]:
    values: dict[str, Decimal] = {}
    for name in _METRIC_NAMES:
        if name not in metrics:
            raise ValueError(f"missing required metric: {name}")
        value = _as_decimal(metrics[name], f"metric {name}")
        _validate_metric_range(name, value, "metric")
        values[name] = value
    return values


def _target_source(contract: Mapping[str, object]) -> Mapping[str, object]:
    if "targets" not in contract:
        return contract
    targets = contract["targets"]
    if not isinstance(targets, Mapping):
        raise TypeError("contract['targets'] must be a mapping")
    return targets


def _target_values(
    contract: Mapping[str, object],
) -> dict[str, Decimal]:
    source = _target_source(contract)
    values: dict[str, Decimal] = {}
    for name in _METRIC_NAMES:
        if name not in source:
            raise ValueError(f"missing required target: {name}")
        value = _as_decimal(source[name], f"target {name}")
        _validate_metric_range(name, value, "target")
        values[name] = value
    return values


def _tier_sequence(value: object, label: str) -> Sequence[object]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise TypeError(f"{label} must be a sequence of mappings")
    return value


def _tier_name(tier: Mapping[object, object], label: str) -> str:
    if "name" not in tier:
        raise ValueError(f"{label} is missing required key 'name'")
    name = tier["name"]
    if not isinstance(name, str):
        raise TypeError(f"{label} name must be a string")
    if not name:
        raise ValueError(f"{label} name must be nonempty")
    return name


def _tier_amount(tier: Mapping[object, object], label: str) -> Decimal:
    if "amount" not in tier:
        raise ValueError(f"{label} is missing required key 'amount'")
    amount = _as_decimal(tier["amount"], f"{label} amount")
    if amount < _ZERO:
        raise ValueError(f"{label} amount must be nonnegative")
    return amount


def _tier_integer(
    tier: Mapping[object, object],
    key: str,
    label: str,
    *,
    default: int | None = None,
) -> int:
    if key not in tier:
        if default is not None:
            return default
        raise ValueError(f"{label} is missing required key {key!r}")
    value = tier[key]
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{label} {key} must be an integer, not bool")
    return value


def _check_tier_keys(
    tier: Mapping[object, object],
    allowed: frozenset[str],
    label: str,
) -> None:
    for key in tier:
        if key not in allowed:
            raise ValueError(f"{label} has unknown key: {key!r}")


def _parse_credit_tiers(value: object) -> tuple[_CreditTier, ...]:
    if value is _MISSING:
        return ()
    sequence = _tier_sequence(value, "credit_tiers")
    tiers: list[_CreditTier] = []
    seen_thresholds: set[int] = set()

    for index, raw_tier in enumerate(sequence):
        label = f"credit_tiers[{index}]"
        if not isinstance(raw_tier, Mapping):
            raise TypeError(f"{label} must be a mapping")
        _check_tier_keys(raw_tier, _CREDIT_KEYS, label)
        name = _tier_name(raw_tier, label)
        amount = _tier_amount(raw_tier, label)
        min_exceeded = _tier_integer(
            raw_tier, "min_exceeded", label, default=0
        )
        if min_exceeded < 0:
            raise ValueError(f"{label} min_exceeded must be >= 0")
        if min_exceeded in seen_thresholds:
            raise ValueError(
                f"duplicate credit min_exceeded threshold: {min_exceeded}"
            )
        seen_thresholds.add(min_exceeded)
        tiers.append(_CreditTier(name, amount, min_exceeded))

    return tuple(tiers)


def _parse_penalty_tiers(value: object) -> tuple[_PenaltyTier, ...]:
    if value is _MISSING:
        return ()
    sequence = _tier_sequence(value, "penalty_tiers")
    tiers: list[_PenaltyTier] = []

    for index, raw_tier in enumerate(sequence):
        label = f"penalty_tiers[{index}]"
        if not isinstance(raw_tier, Mapping):
            raise TypeError(f"{label} must be a mapping")
        _check_tier_keys(raw_tier, _PENALTY_KEYS, label)
        name = _tier_name(raw_tier, label)
        amount = _tier_amount(raw_tier, label)
        min_violations = _tier_integer(raw_tier, "min_violations", label)
        if not 1 <= min_violations <= 4:
            raise ValueError(f"{label} min_violations must be in [1, 4]")
        max_violations = _tier_integer(
            raw_tier, "max_violations", label, default=4
        )
        if not min_violations <= max_violations <= 4:
            raise ValueError(
                f"{label} max_violations must be in "
                f"[{min_violations}, 4]"
            )
        tiers.append(
            _PenaltyTier(name, amount, min_violations, max_violations)
        )

    for index, first in enumerate(tiers):
        for second in tiers[index + 1 :]:
            overlap_low = max(first.min_violations, second.min_violations)
            overlap_high = min(first.max_violations, second.max_violations)
            if overlap_low <= overlap_high:
                raise ValueError(
                    "overlapping penalty ranges: "
                    f"{first.name!r} and {second.name!r}"
                )

    return tuple(tiers)


def _validate_unique_tier_names(
    credit_tiers: Sequence[_CreditTier],
    penalty_tiers: Sequence[_PenaltyTier],
) -> None:
    seen: set[str] = set()
    for tier in (*credit_tiers, *penalty_tiers):
        if tier.name in seen:
            raise ValueError(f"duplicate tier name: {tier.name!r}")
        seen.add(tier.name)


def _is_exceeded(name: str, actual: Decimal, target: Decimal) -> bool:
    if name in ("uptime_pct", "throughput_rpm"):
        return actual > target
    return actual < target


def _select_credit_tier(
    tiers: Sequence[_CreditTier],
    *,
    compliant: bool,
    exceeded_count: int,
) -> tuple[str | None, str]:
    if not compliant:
        return None, "0"

    eligible = [
        tier for tier in tiers if exceeded_count >= tier.min_exceeded
    ]
    if not eligible:
        return None, "0"

    greatest = max(tier.min_exceeded for tier in eligible)
    selected = [tier for tier in eligible if tier.min_exceeded == greatest]
    if len(selected) != 1:
        raise ValueError(
            f"ambiguous credit tiers at min_exceeded={greatest}"
        )
    tier = selected[0]
    return tier.name, _canonical_decimal(tier.amount)


def _select_penalty_tier(
    tiers: Sequence[_PenaltyTier],
    *,
    compliant: bool,
    violation_count: int,
) -> tuple[str | None, str]:
    if compliant:
        return None, "0"

    eligible = [
        tier
        for tier in tiers
        if tier.min_violations <= violation_count <= tier.max_violations
    ]
    if not eligible:
        return None, "0"
    if len(eligible) > 1:
        names = ", ".join(repr(tier.name) for tier in eligible)
        raise ValueError(
            "ambiguous penalty tiers for "
            f"{violation_count} violations: {names}"
        )

    # The greatest minimum is the most severe matching tier.  Eager overlap
    # validation normally makes this a single-element choice.
    greatest = max(tier.min_violations for tier in eligible)
    selected = [tier for tier in eligible if tier.min_violations == greatest]
    if len(selected) != 1:
        raise ValueError(
            f"ambiguous penalty tiers at min_violations={greatest}"
        )
    tier = selected[0]
    return tier.name, _canonical_decimal(tier.amount)


def evaluate_sla_compliance(
    metrics: Mapping[str, object], contract: Mapping[str, object]
) -> dict[str, Any]:
    """Evaluate canonical SLA metrics against targets and tier schedules.

    See the module docstring for the complete input, validation, tier, and
    output contract.  Inputs are never mutated.
    """
    if not isinstance(metrics, Mapping):
        raise TypeError("metrics must be a mapping")
    if not isinstance(contract, Mapping):
        raise TypeError("contract must be a mapping")

    actual_values = _metric_values(metrics)
    target_values = _target_values(contract)

    credit_tiers = _parse_credit_tiers(contract.get("credit_tiers", _MISSING))
    penalty_tiers = _parse_penalty_tiers(
        contract.get("penalty_tiers", _MISSING)
    )
    _validate_unique_tier_names(credit_tiers, penalty_tiers)

    checks: dict[str, dict[str, object]] = {}
    violations: list[str] = []
    exceeded_count = 0

    for name, comparator in _METRIC_SPECS:
        actual = actual_values[name]
        target = target_values[name]
        if comparator == ">=":
            passed = actual >= target
        else:
            passed = actual <= target
        checks[name] = {
            "actual": _canonical_decimal(actual),
            "target": _canonical_decimal(target),
            "comparator": comparator,
            "passed": passed,
        }
        if not passed:
            violations.append(name)
        elif _is_exceeded(name, actual, target):
            exceeded_count += 1

    compliant = not violations
    credit_tier, credit_amount = _select_credit_tier(
        credit_tiers,
        compliant=compliant,
        exceeded_count=exceeded_count,
    )
    penalty_tier, penalty_amount = _select_penalty_tier(
        penalty_tiers,
        compliant=compliant,
        violation_count=len(violations),
    )

    return {
        "compliant": compliant,
        "checks": checks,
        "violations": violations,
        "credit_tier": credit_tier,
        "credit_amount": credit_amount,
        "penalty_tier": penalty_tier,
        "penalty_amount": penalty_amount,
    }