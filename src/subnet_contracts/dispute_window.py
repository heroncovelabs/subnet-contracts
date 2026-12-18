"""Deterministic dispute-window evaluation over UTC deadlines.

The public entry point is :func:`evaluate_dispute_window`.  It answers a
single question -- is a dispute still inside its base window, inside an
extended window, or expired -- using only the two caller-supplied instants.
The wall clock is never read, inputs are never mutated, and repeated calls
with equivalent inputs always return the same dictionary.

Timestamp inputs
----------------
``opened_at_utc`` and ``now_utc`` accept the same forms:

* :class:`datetime.datetime`: naive values are interpreted as UTC; aware
  values are converted to UTC.
* :class:`datetime.date` (and therefore not ``datetime``): midnight UTC on
  that date.
* ``int`` or ``float``: Unix seconds in UTC.  ``bool`` is rejected even
  though it is an ``int`` subclass.  Out-of-range values raise
  :class:`ValueError`.
* ISO-8601 string, with an optional trailing ``Z``/``z`` or an explicit
  UTC offset.  Surrounding whitespace is ignored.  Empty or unparseable
  strings raise :class:`ValueError`.

Unsupported types raise :class:`TypeError`.  All messages are prefixed with
the offending field name (``opened_at_utc`` or ``now_utc``).

Validation
----------
``window_seconds`` is the base window length in seconds.  It must be a
non-negative integer (bools rejected): a non-integer raises
:class:`TypeError`, and a negative value raises :class:`ValueError`.

``max_extensions`` must be a non-negative integer under the same rules.
``extensions`` must likewise be a non-negative integer and must not exceed
``max_extensions``; ``extensions > max_extensions`` raises
:class:`ValueError`.

Extension arithmetic
--------------------
``base_deadline = opened_at_utc + window_seconds``.  Each extension adds one
full base window, so
``extended_deadline = base_deadline + extensions * window_seconds``.
With ``extensions == 0`` the two deadlines are identical.

Boundary semantics and remaining time
-------------------------------------
Deadline instants are inclusive for the open and extended states:

* ``"open"`` when ``now <= base_deadline``;
* ``"extended"`` when ``base_deadline < now <= extended_deadline`` (only
  reachable when ``extensions > 0``);
* ``"expired"`` when ``now > extended_deadline``.

``remaining_seconds`` is ``max(0, int((extended_deadline - now)
.total_seconds()))``.  It is always a non-negative :class:`int`; fractional
seconds are truncated toward zero, and an expired window reports ``0``.

Output
------
The returned plain :class:`dict` has exactly these keys, in insertion order:

``opened_at_utc``, ``now_utc``, ``window_seconds``, ``extensions``,
``max_extensions``, ``base_deadline_utc``, ``extended_deadline_utc``,
``remaining_seconds``, ``state``.

The four timestamp values are canonical UTC ISO-8601 strings produced by
``dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")`` and thus
end in ``Z``.  The three configuration values and ``remaining_seconds`` are
ints, and ``state`` is one of ``"open"``, ``"extended"``, ``"expired"``.

The implementation uses only the Python standard library and is
deterministic under repeated calls and equivalent timestamp
representations.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any

__all__ = ["evaluate_dispute_window"]

_UTC = timezone.utc


def _parse_timestamp(value: Any, field: str) -> datetime:
    """Parse a supported timestamp value and return an aware UTC datetime."""

    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, date):
        parsed = datetime(value.year, value.month, value.day, tzinfo=_UTC)
    elif isinstance(value, bool):
        raise TypeError(f"{field}: bool is not a supported timestamp")
    elif isinstance(value, (int, float)):
        try:
            parsed = datetime.fromtimestamp(value, tz=_UTC)
        except (ValueError, OverflowError, OSError):
            raise ValueError(f"{field}: Unix timestamp is out of range") from None
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            raise ValueError(f"{field}: must not be empty")
        if text.endswith(("Z", "z")):
            text = text[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except (TypeError, ValueError, OverflowError):
            raise ValueError(
                f"{field}: must be an ISO-8601 timestamp"
            ) from None
    else:
        raise TypeError(
            f"{field}: must be a datetime, date, Unix seconds, "
            "or ISO-8601 string"
        )

    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return parsed.replace(tzinfo=_UTC)
    try:
        return parsed.astimezone(_UTC)
    except (ValueError, OverflowError, OSError):
        raise ValueError(f"{field}: cannot be normalized to UTC") from None


def _validate_integer(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{field}: must be an integer")
    if value < 0:
        raise ValueError(f"{field}: must be >= 0")
    return value


def _format_utc(value: datetime) -> str:
    return value.astimezone(_UTC).isoformat().replace("+00:00", "Z")


def evaluate_dispute_window(
    opened_at_utc: Any,
    now_utc: Any,
    *,
    window_seconds: int = 3600,
    extensions: int = 0,
    max_extensions: int = 2,
) -> dict:
    """Evaluate a dispute window and return the deterministic result dict.

    See the module docstring for accepted timestamp forms, validation
    rules, extension arithmetic, inclusive deadline semantics, and the
    exact output shape.  ``opened_at_utc`` and ``now_utc`` are required
    positional arguments; ``window_seconds``, ``extensions``, and
    ``max_extensions`` are keyword-only.
    """

    opened = _parse_timestamp(opened_at_utc, "opened_at_utc")
    now = _parse_timestamp(now_utc, "now_utc")

    window_seconds = _validate_integer(window_seconds, "window_seconds")
    max_extensions = _validate_integer(max_extensions, "max_extensions")
    extensions = _validate_integer(extensions, "extensions")
    if extensions > max_extensions:
        raise ValueError("extensions: must be <= max_extensions")

    base_deadline = opened + timedelta(seconds=window_seconds)
    extended_deadline = base_deadline + timedelta(
        seconds=extensions * window_seconds
    )

    remaining_seconds = max(
        0, int((extended_deadline - now).total_seconds())
    )

    if now <= base_deadline:
        state = "open"
    elif now <= extended_deadline:
        state = "extended"
    else:
        state = "expired"

    return {
        "opened_at_utc": _format_utc(opened),
        "now_utc": _format_utc(now),
        "window_seconds": window_seconds,
        "extensions": extensions,
        "max_extensions": max_extensions,
        "base_deadline_utc": _format_utc(base_deadline),
        "extended_deadline_utc": _format_utc(extended_deadline),
        "remaining_seconds": remaining_seconds,
        "state": state,
    }