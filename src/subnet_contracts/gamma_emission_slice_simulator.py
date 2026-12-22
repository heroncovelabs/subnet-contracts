"""Subnet Gamma emission-slice simulator (pure stdlib, deterministic).

Projects how many public repo Graded tasks a month of subnet emission can fund
when a given percentage of that emission is directed to public repo Graded work.

The projection is moat-safe: it only consumes public inputs (emission share,
daily emission, token price, published per-task Graded price) and only reports
public repo volume. Private repo work is not modelled and no internal
accounting figures are accepted or emitted.

All arithmetic uses :class:`decimal.Decimal` in a local context, so results are
exact and independent of the caller's decimal context or float rounding.
"""

from __future__ import annotations

import decimal
from dataclasses import dataclass
from decimal import Decimal
from typing import Iterable, Union

Number = Union[int, str, Decimal]

DEFAULT_DAYS_PER_MONTH = 30
MAX_DAYS_PER_MONTH = 31
TOKEN_QUANTUM = Decimal("0.000000001")  # 1 rao
USD_QUANTUM = Decimal("0.01")
SIGNATURE = "The Ormas team"

_CONTEXT = decimal.Context(prec=50, rounding=decimal.ROUND_HALF_EVEN, traps=[decimal.InvalidOperation])


@dataclass(frozen=True)
class EmissionSliceProjection:
    """Monthly public repo Graded task volume funded by one emission slice."""

    emission_percent: Decimal
    days_per_month: int
    monthly_slice_tokens: Decimal
    monthly_slice_usd: Decimal
    graded_task_price_usd: Decimal
    funded_public_repo_graded_tasks: int

    def to_dict(self) -> dict[str, object]:
        """Return a JSON-friendly dict with decimals rendered as strings."""
        return {
            "emission_percent": str(self.emission_percent),
            "days_per_month": self.days_per_month,
            "monthly_slice_tokens": str(self.monthly_slice_tokens),
            "monthly_slice_usd": str(self.monthly_slice_usd),
            "graded_task_price_usd": str(self.graded_task_price_usd),
            "funded_public_repo_graded_tasks": self.funded_public_repo_graded_tasks,
        }


def _to_decimal(name: str, value: object) -> Decimal:
    """Convert an int, str or Decimal to a finite Decimal; reject everything else."""
    if isinstance(value, bool) or not isinstance(value, (int, str, Decimal)):
        raise TypeError(f"{name} must be an int, str or Decimal, got {type(value).__name__}")
    try:
        result = Decimal(value.strip() if isinstance(value, str) else value)
    except decimal.InvalidOperation:
        raise ValueError(f"{name} is not a valid number: {value!r}") from None
    if not result.is_finite():
        raise ValueError(f"{name} must be finite, got {value!r}")
    return result


def _require_positive(name: str, value: Decimal) -> Decimal:
    if value <= 0:
        raise ValueError(f"{name} must be > 0, got {value}")
    return value


def simulate_emission_slice(
    emission_percent: Number,
    daily_emission_tokens: Number,
    token_price_usd: Number,
    graded_task_price_usd: Number,
    *,
    days_per_month: int = DEFAULT_DAYS_PER_MONTH,
) -> EmissionSliceProjection:
    """Project monthly funded public repo Graded tasks for one emission percentage.

    ``emission_percent`` is the share (0-100 inclusive) of subnet Gamma's daily
    emission directed to public repo Graded work. The monthly slice value is
    ``daily_emission_tokens * percent / 100 * days_per_month * token_price_usd``
    and the funded task count is that value divided by ``graded_task_price_usd``,
    rounded down to whole tasks. Reported token and USD figures are rounded
    down to 1 rao and 1 cent respectively.

    Raises ``TypeError`` for non-numeric inputs (bools and floats included) and
    ``ValueError`` for non-finite, out-of-range or non-positive values.
    """
    percent = _to_decimal("emission_percent", emission_percent)
    if not Decimal(0) <= percent <= Decimal(100):
        raise ValueError(f"emission_percent must be within [0, 100], got {percent}")
    daily_tokens = _require_positive("daily_emission_tokens", _to_decimal("daily_emission_tokens", daily_emission_tokens))
    price = _require_positive("token_price_usd", _to_decimal("token_price_usd", token_price_usd))
    task_price = _require_positive(
        "graded_task_price_usd", _to_decimal("graded_task_price_usd", graded_task_price_usd)
    )
    if isinstance(days_per_month, bool) or not isinstance(days_per_month, int):
        raise TypeError(f"days_per_month must be an int, got {type(days_per_month).__name__}")
    if not 1 <= days_per_month <= MAX_DAYS_PER_MONTH:
        raise ValueError(f"days_per_month must be within [1, {MAX_DAYS_PER_MONTH}], got {days_per_month}")

    with decimal.localcontext(_CONTEXT):
        slice_tokens = daily_tokens * percent / 100 * days_per_month
        slice_usd = slice_tokens * price
        tasks = int((slice_usd / task_price).to_integral_value(rounding=decimal.ROUND_FLOOR))
        return EmissionSliceProjection(
            emission_percent=percent,
            days_per_month=days_per_month,
            monthly_slice_tokens=slice_tokens.quantize(TOKEN_QUANTUM, rounding=decimal.ROUND_DOWN),
            monthly_slice_usd=slice_usd.quantize(USD_QUANTUM, rounding=decimal.ROUND_DOWN),
            graded_task_price_usd=task_price,
            funded_public_repo_graded_tasks=tasks,
        )


def sweep_emission_slices(
    emission_percents: Iterable[Number],
    daily_emission_tokens: Number,
    token_price_usd: Number,
    graded_task_price_usd: Number,
    *,
    days_per_month: int = DEFAULT_DAYS_PER_MONTH,
) -> list[EmissionSliceProjection]:
    """Simulate several emission percentages, returned in ascending percent order.

    Raises ``ValueError`` if the sweep is empty or repeats a percentage.
    """
    projections = [
        simulate_emission_slice(
            percent,
            daily_emission_tokens,
            token_price_usd,
            graded_task_price_usd,
            days_per_month=days_per_month,
        )
        for percent in emission_percents
    ]
    if not projections:
        raise ValueError("emission_percents must not be empty")
    projections.sort(key=lambda p: p.emission_percent)
    for previous, current in zip(projections, projections[1:]):
        if previous.emission_percent == current.emission_percent:
            raise ValueError(f"duplicate emission_percent: {current.emission_percent}")
    return projections


def render_projection_summary(projections: Iterable[EmissionSliceProjection]) -> str:
    """Render a plain-text public summary of projections, signed by the team."""
    rows = list(projections)
    if not rows:
        raise ValueError("projections must not be empty")
    lines = ["Subnet Gamma emission-slice projection (public repo Graded tasks per month)"]
    for row in rows:
        lines.append(
            f"- {row.emission_percent}% of emission over {row.days_per_month} days: "
            f"{row.monthly_slice_usd} USD funds {row.funded_public_repo_graded_tasks} "
            f"public repo Graded tasks at {row.graded_task_price_usd} USD each"
        )
    lines.append("Private repo work is not included in this projection.")
    lines.append(f"-- {SIGNATURE}")
    return "\n".join(lines) + "\n"
