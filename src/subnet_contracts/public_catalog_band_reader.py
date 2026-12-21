"""Public catalog pricing band reader.

Formats coarse size-class reference ranges from a public repo catalog and
flags stale catalog timestamps.  Deterministic: the reference time is always
passed in explicitly.  Standard library only.

Entry shape::

    {"size_class": "small", "low": "10", "high": "25",
     "currency": "USD", "updated_at": "2026-01-01T00:00:00Z"}

Graded output only shows coarse bands rounded outward to a step, never exact
figures.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

__all__ = [
    "DEFAULT_MAX_AGE_DAYS",
    "coarse_band",
    "format_band",
    "is_stale",
    "parse_timestamp",
    "read_catalog",
]

DEFAULT_MAX_AGE_DAYS = 30
_SIZE_ORDER = {"small": 0, "medium": 1, "large": 2}


def parse_timestamp(value: Any) -> datetime:
    """Parse an ISO-8601 string (``Z`` allowed); naive values are UTC."""
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str) and value.strip():
        text = value.strip()
        if text.endswith(("Z", "z")):
            text = text[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(text)
        except ValueError as exc:
            raise ValueError(f"invalid timestamp: {value!r}") from exc
    else:
        raise ValueError(f"invalid timestamp: {value!r}")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def is_stale(updated_at: Any, now: Any, max_age_days: int = DEFAULT_MAX_AGE_DAYS) -> bool:
    """True when ``updated_at`` is older than ``max_age_days`` before ``now``."""
    if isinstance(max_age_days, bool) or not isinstance(max_age_days, int) or max_age_days < 0:
        raise ValueError("max_age_days must be a non-negative integer")
    age = parse_timestamp(now) - parse_timestamp(updated_at)
    return age > timedelta(days=max_age_days)


def _to_decimal(value: Any, label: str) -> Decimal:
    if isinstance(value, bool) or isinstance(value, float):
        raise TypeError(f"{label}: must be an int, Decimal or decimal string")
    try:
        number = value if isinstance(value, Decimal) else Decimal(str(value).strip())
    except InvalidOperation as exc:
        raise ValueError(f"{label}: not a number: {value!r}") from exc
    if not number.is_finite() or number < 0:
        raise ValueError(f"{label}: must be finite and >= 0")
    return number


def coarse_band(low: Any, high: Any, step: int = 5) -> tuple[int, int]:
    """Round ``low`` down and ``high`` up to a multiple of ``step``."""
    if isinstance(step, bool) or not isinstance(step, int) or step <= 0:
        raise ValueError("step must be a positive integer")
    lo = _to_decimal(low, "low")
    hi = _to_decimal(high, "high")
    if hi < lo:
        raise ValueError("high must be >= low")
    s = Decimal(step)
    lo_c = int((lo / s).to_integral_value(rounding="ROUND_FLOOR") * s)
    hi_c = int((hi / s).to_integral_value(rounding="ROUND_CEILING") * s)
    return lo_c, hi_c


def format_band(entry: Mapping[str, Any], step: int = 5) -> str:
    """Format one entry, e.g. ``"small: USD 10-25"``."""
    if not isinstance(entry, Mapping):
        raise TypeError("entry must be a mapping")
    size = entry.get("size_class")
    if not isinstance(size, str) or not size.strip():
        raise ValueError("size_class: must be a non-empty string")
    currency = entry.get("currency", "USD")
    if not isinstance(currency, str) or not currency.strip():
        raise ValueError("currency: must be a non-empty string")
    lo, hi = coarse_band(entry.get("low"), entry.get("high"), step)
    return f"{size.strip()}: {currency.strip().upper()} {lo}-{hi}"


def read_catalog(
    entries: Sequence[Mapping[str, Any]],
    now: Any,
    max_age_days: int = DEFAULT_MAX_AGE_DAYS,
    step: int = 5,
) -> list[dict[str, Any]]:
    """Return rows ordered by size class then name, each with a stale flag.

    Inputs are not mutated.  Row keys: ``size_class``, ``band``, ``updated_at``
    and ``stale``.
    """
    if isinstance(entries, (str, bytes)) or not isinstance(entries, Sequence):
        raise TypeError("entries must be a sequence of mappings")
    rows = []
    for entry in entries:
        text = format_band(entry, step)
        stamp = entry.get("updated_at")
        rows.append(
            {
                "size_class": entry["size_class"].strip(),
                "band": text,
                "updated_at": parse_timestamp(stamp).isoformat(),
                "stale": is_stale(stamp, now, max_age_days),
            }
        )
    rows.sort(key=lambda r: (_SIZE_ORDER.get(r["size_class"], len(_SIZE_ORDER)), r["size_class"]))
    return rows
