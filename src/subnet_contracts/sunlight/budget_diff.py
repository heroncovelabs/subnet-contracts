"""Deterministic proposed-vs-adopted public budget line-item diffs.

The engine compares municipal, county or state public-record budget line
items.  It reports exact signed amount changes and never comments on people or
policy choices.  Only the Python standard library is used; all money and
percentage arithmetic uses :class:`decimal.Decimal`.

Input forms
-----------
Each side may be a direct sequence of line mappings::

    [
        {"line_id": "public-safety", "amount": "1250000.00"},
        {"account_code": "3100", "amount": 42000},
    ]

or a snapshot mapping with a ``lines`` collection and optional official
source metadata::

    {
        "source_url": "https://records.example.gov/fy2027-proposed.pdf",
        "source_title": "FY2027 Proposed Budget",
        "retrieved_at": "2026-05-01T00:00:00Z",
        "lines": [...],
    }

``lines`` may itself be a mapping keyed by line ID.  A nested ``source``
mapping is also accepted; its fields are ``url`` (or ``source_url``),
``title`` (or ``source_title``) and ``retrieved_at``.  Flat ``source_url``,
``source_title`` and ``retrieved_at`` fields override the nested mapping.

Line identity is read from ``line_id``, ``id`` or ``account_code`` (in that
order) and normalized to a non-blank string.  A line must have an ``amount``
that is a :class:`~decimal.Decimal`, an ``int`` (not ``bool``) or a decimal
string; floats, booleans, non-finite values and malformed strings are
rejected.  Amounts may be negative or zero.  Duplicate identities within one
side are rejected.

Source precedence
-----------------
Line-level source fields override snapshot-level source fields.  A citation
is the mapping ``{"source_url": str, "title": str | None, "retrieved_at":
str | None}``; ``source_url`` must be an absolute HTTP(S) URL.  A side with
no source metadata has ``None`` provenance.  New lines have no proposed-side
citation and removed lines have no adopted-side citation.

Output
------
:func:`diff_budget_lines` returns ``proposed_source``, ``adopted_source``,
``lines`` sorted by line ID, and ``totals``.  Every line has ``line_id``,
``status`` (``"changed"``, ``"unchanged"``, ``"new"`` or ``"removed"``),
``proposed``, ``adopted``, ``delta``, ``percentage``, ``proposed_source`` and
``adopted_source``.  A missing side is represented by ``Decimal(0)`` for
arithmetic while ``status`` preserves the new/removed distinction.

For ordinary lines ``percentage`` is::

    (adopted - proposed) / abs(proposed) * 100

The denominator is the absolute proposed amount, so the sign follows the
signed delta: with a proposed amount of ``-100``, an adopted amount of
``-150`` has ``delta == -50`` and ``percentage == -50``.  A zero proposed
baseline has no meaningful percentage, so ``percentage`` is ``None``.

:func:`summarize_budget_diff` accepts the result of
:func:`diff_budget_lines` (or an equivalent mapping) and returns
``counts`` for all four statuses, ``proposed_total``, ``adopted_total``,
exact ``delta`` and overall ``percentage``.  Totals are
recomputed from the lines; if the input carries ``totals``, they must
reconcile.  Inputs are never mutated.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import (
    Context,
    Decimal,
    Inexact,
    InvalidOperation,
    MAX_EMAX,
    MAX_PREC,
    MIN_EMIN,
    Overflow,
    localcontext,
)
from typing import Any
from urllib.parse import urlsplit

__all__ = ["diff_budget_lines", "summarize_budget_diff"]

_STATUSES = ("changed", "unchanged", "new", "removed")
_IDENTITY_FIELDS = ("line_id", "id", "account_code")
_ZERO = Decimal(0)
_HUNDRED = Decimal(100)

# Money addition/subtraction must be exact even for large, mixed-scale
# amounts.  Unexpected rounding is an error rather than a silent wrong total.
_EXACT_CONTEXT = Context(
    prec=MAX_PREC,
    Emax=MAX_EMAX,
    Emin=MIN_EMIN,
    traps=[Inexact, InvalidOperation, Overflow],
)
# Percentages may repeat, so they are not trapped as inexact.  A fixed
# precision keeps results deterministic regardless of the caller's context.
_PERCENT_CONTEXT = Context(
    prec=28,
    Emax=MAX_EMAX,
    Emin=MIN_EMIN,
    traps=[InvalidOperation, Overflow],
)


def _identifier(value: Any, label: str) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise TypeError(f"{label}: must be a string or integer identifier")
    text = str(value).strip()
    if not text:
        raise ValueError(f"{label}: must not be blank")
    return text


def _amount(value: Any, label: str) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (Decimal, int, str)):
        raise TypeError(f"{label}: must be a Decimal, int or decimal string")
    if isinstance(value, str):
        text = value.strip()
        if not text:
            raise ValueError(f"{label}: must not be blank")
        try:
            amount = Decimal(text)
        except InvalidOperation:
            raise ValueError(f"{label}: not a valid decimal amount") from None
    else:
        amount = Decimal(value)
    if not amount.is_finite():
        raise ValueError(f"{label}: must be finite")
    # Canonicalize signed zero so equal amounts always compare and render the
    # same way.
    return _ZERO if amount == 0 else amount


def _source_url(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{label}: must be a string")
    url = value.strip()
    if not url:
        raise ValueError(f"{label}: must be non-empty")
    if any(char.isspace() or ord(char) < 0x20 or ord(char) == 0x7F for char in url):
        raise ValueError(f"{label}: must not contain whitespace or control characters")
    try:
        parts = urlsplit(url)
        parts.port
    except ValueError:
        raise ValueError(f"{label}: is not a valid absolute URL") from None
    if parts.scheme.lower() not in ("http", "https"):
        raise ValueError(f"{label}: must use the http or https scheme")
    if not parts.hostname:
        raise ValueError(f"{label}: must include a hostname")
    if parts.username is not None or parts.password is not None:
        raise ValueError(f"{label}: must not include credentials")
    return url


def _source_text(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{label}: must be a string")
    text = value.strip()
    if not text:
        raise ValueError(f"{label}: must be non-empty")
    return text


def _citation(
    mapping: Mapping[str, Any],
    label: str,
    base: Mapping[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Build a normalized citation, merging over ``base`` when supplied."""
    values: dict[str, Any] = {
        "source_url": None,
        "title": None,
        "retrieved_at": None,
    }
    if base is not None:
        values.update(base)

    nested = mapping.get("source")
    nested_present = False
    if nested is not None:
        if not isinstance(nested, Mapping):
            raise TypeError(f"{label}.source: must be a mapping")
        nested_present = bool(nested)
        nested_url = nested.get("source_url")
        if nested_url is None:
            nested_url = nested.get("url")
        if nested_url is not None:
            values["source_url"] = _source_url(
                nested_url, f"{label}.source.source_url"
            )
        nested_title = nested.get("source_title")
        if nested_title is None:
            nested_title = nested.get("title")
        if nested_title is not None:
            values["title"] = _source_text(nested_title, f"{label}.source.title")
        if nested.get("retrieved_at") is not None:
            values["retrieved_at"] = _source_text(
                nested["retrieved_at"], f"{label}.source.retrieved_at"
            )

    if mapping.get("source_url") is not None:
        values["source_url"] = _source_url(
            mapping["source_url"], f"{label}.source_url"
        )
    if mapping.get("source_title") is not None:
        values["title"] = _source_text(
            mapping["source_title"], f"{label}.source_title"
        )
    if mapping.get("retrieved_at") is not None:
        values["retrieved_at"] = _source_text(
            mapping["retrieved_at"], f"{label}.retrieved_at"
        )

    if values["source_url"] is None:
        if (
            nested_present
            or values["title"] is not None
            or values["retrieved_at"] is not None
        ):
            raise ValueError(f"{label}: source metadata requires source_url")
        return None if base is None else dict(base)
    return values


def _line_identity(
    line: Mapping[str, Any], label: str, key: Any = None
) -> str:
    keyed = None if key is None else _identifier(key, f"{label} key")
    for field in _IDENTITY_FIELDS:
        if field in line:
            identity = _identifier(line[field], f"{label}.{field}")
            if keyed is not None and identity != keyed:
                raise ValueError(
                    f"{label}.{field}: does not match mapping key {keyed!r}"
                )
            return identity
    if keyed is not None:
        return keyed
    raise ValueError(f"{label}: missing line_id, id or account_code")


def _line_entries(raw: Any, label: str) -> list[tuple[Any, Any, str]]:
    if isinstance(raw, Mapping):
        return [
            (key, raw[key], f"{label}[{key!r}]")
            for key in sorted(raw, key=lambda item: str(item))
        ]
    if isinstance(raw, (str, bytes, bytearray)) or not isinstance(raw, Sequence):
        raise TypeError(f"{label}: must be a sequence of budget lines")
    return [
        (None, entry, f"{label}[{index}]") for index, entry in enumerate(raw)
    ]


def _normalize_budget(
    value: Any, label: str
) -> tuple[dict[str, Any] | None, dict[str, dict[str, Any]]]:
    snapshot_source = None
    if isinstance(value, Mapping) and "lines" in value:
        snapshot_source = _citation(value, label)
        raw_lines = value["lines"]
        lines_label = f"{label}.lines"
    else:
        raw_lines = value
        lines_label = label

    records: dict[str, dict[str, Any]] = {}
    for key, entry, entry_label in _line_entries(raw_lines, lines_label):
        if not isinstance(entry, Mapping):
            raise TypeError(f"{entry_label}: must be a mapping")
        line_id = _line_identity(entry, entry_label, key)
        if line_id in records:
            raise ValueError(
                f"{lines_label}: duplicate line ID {line_id!r}"
            )
        if "amount" not in entry:
            raise ValueError(f"{entry_label}: missing amount")
        records[line_id] = {
            "amount": _amount(entry["amount"], f"{entry_label}.amount"),
            "source": _citation(entry, entry_label, snapshot_source),
        }
    return snapshot_source, records


def _percentage(proposed: Decimal, delta: Decimal) -> Decimal | None:
    if proposed == 0:
        return None
    with localcontext(_PERCENT_CONTEXT):
        return delta / abs(proposed) * _HUNDRED


def _totals(
    proposed_total: Decimal, adopted_total: Decimal, delta: Decimal
) -> dict[str, Any]:
    return {
        "proposed": proposed_total,
        "adopted": adopted_total,
        "delta": delta,
        "percentage": _percentage(proposed_total, delta),
    }


def diff_budget_lines(proposed: Any, adopted: Any) -> dict[str, Any]:
    """Compare proposed and adopted budget lines deterministically.

    ``proposed`` and ``adopted`` accept the line sequence or snapshot mapping
    forms documented in the module docstring.  Returns per-line exact deltas,
    percentage changes and official source citations plus reconciled totals.
    """
    proposed_source, old = _normalize_budget(proposed, "proposed")
    adopted_source, new = _normalize_budget(adopted, "adopted")

    lines: list[dict[str, Any]] = []
    with localcontext(_EXACT_CONTEXT):
        for line_id in sorted(old.keys() | new.keys()):
            before = old.get(line_id)
            after = new.get(line_id)
            if before is None:
                status = "new"
                proposed_amount = _ZERO
                adopted_amount = after["amount"]
                proposed_line_source = None
                adopted_line_source = after["source"]
            elif after is None:
                status = "removed"
                proposed_amount = before["amount"]
                adopted_amount = _ZERO
                proposed_line_source = before["source"]
                adopted_line_source = None
            else:
                proposed_amount = before["amount"]
                adopted_amount = after["amount"]
                status = (
                    "unchanged" if proposed_amount == adopted_amount else "changed"
                )
                proposed_line_source = before["source"]
                adopted_line_source = after["source"]
            delta = adopted_amount - proposed_amount
            lines.append(
                {
                    "line_id": line_id,
                    "status": status,
                    "proposed": proposed_amount,
                    "adopted": adopted_amount,
                    "delta": delta,
                    "percentage": _percentage(proposed_amount, delta),
                    "proposed_source": proposed_line_source,
                    "adopted_source": adopted_line_source,
                }
            )

        proposed_total = sum(
            (record["amount"] for record in old.values()), _ZERO
        )
        adopted_total = sum(
            (record["amount"] for record in new.values()), _ZERO
        )
        total_delta = adopted_total - proposed_total

    return {
        "proposed_source": proposed_source,
        "adopted_source": adopted_source,
        "lines": lines,
        "totals": _totals(proposed_total, adopted_total, total_delta),
    }


def _summary_line_id(value: Any, label: str) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise TypeError(f"{label}: must be a string or integer identifier")
    return _identifier(value, label)


def _validate_totals(
    totals: Any,
    proposed_total: Decimal,
    adopted_total: Decimal,
    delta: Decimal,
    percentage: Decimal | None,
) -> None:
    if not isinstance(totals, Mapping):
        raise TypeError("diff_result.totals: must be a mapping")
    expected = {
        "proposed": proposed_total,
        "adopted": adopted_total,
        "delta": delta,
        "percentage": percentage,
    }
    for field, expected_value in expected.items():
        if field not in totals:
            continue
        label = f"diff_result.totals.{field}"
        supplied = totals[field]
        if field == "percentage":
            if expected_value is None:
                if supplied is not None:
                    raise ValueError(f"{label}: does not reconcile with lines")
                continue
            if supplied is None:
                raise ValueError(f"{label}: does not reconcile with lines")
            actual = _amount(supplied, label)
        else:
            actual = _amount(supplied, label)
        if actual != expected_value:
            raise ValueError(f"{label}: does not reconcile with lines")


def summarize_budget_diff(diff_result: Any) -> dict[str, Any]:
    """Summarize a diff result with reconciled totals and status counts.

    ``diff_result`` must be a mapping with a ``lines`` sequence whose entries
    carry ``line_id``, ``status``, ``proposed`` and ``adopted``.  Amounts are
    revalidated, so JSON-style decimal strings are accepted.  Malformed lines,
    duplicate IDs and inconsistent ``totals`` (when supplied) are rejected.
    """
    if not isinstance(diff_result, Mapping):
        raise TypeError("diff_result: must be a mapping")
    if "lines" not in diff_result:
        raise ValueError("diff_result: missing lines")
    raw_lines = diff_result["lines"]
    if isinstance(raw_lines, (str, bytes, bytearray)) or not isinstance(
        raw_lines, Sequence
    ):
        raise TypeError("diff_result.lines: must be a sequence")

    counts = {status: 0 for status in _STATUSES}
    seen: set[str] = set()
    proposed_total = _ZERO
    adopted_total = _ZERO
    with localcontext(_EXACT_CONTEXT):
        for index, line in enumerate(raw_lines):
            label = f"diff_result.lines[{index}]"
            if not isinstance(line, Mapping):
                raise TypeError(f"{label}: must be a mapping")
            if "line_id" not in line:
                raise ValueError(f"{label}: missing line_id")
            line_id = _summary_line_id(line["line_id"], f"{label}.line_id")
            if line_id in seen:
                raise ValueError(f"{label}.line_id: duplicate line ID {line_id!r}")
            seen.add(line_id)
            status = line.get("status")
            if not isinstance(status, str) or status not in counts:
                raise ValueError(f"{label}.status: unknown status {status!r}")
            if "proposed" not in line or "adopted" not in line:
                raise ValueError(f"{label}: missing proposed or adopted amount")
            proposed_amount = _amount(line["proposed"], f"{label}.proposed")
            adopted_amount = _amount(line["adopted"], f"{label}.adopted")
            counts[status] += 1
            proposed_total += proposed_amount
            adopted_total += adopted_amount
        delta = adopted_total - proposed_total

    percentage = _percentage(proposed_total, delta)
    if "totals" in diff_result:
        _validate_totals(
            diff_result["totals"],
            proposed_total,
            adopted_total,
            delta,
            percentage,
        )

    return {
        "counts": counts,
        "proposed_total": proposed_total,
        "adopted_total": adopted_total,
        "delta": delta,
        "percentage": percentage,
    }