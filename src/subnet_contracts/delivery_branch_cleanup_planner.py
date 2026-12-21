"""Plan safe pruning of delivery branches in a client repository.

A delivery branch is a short-lived ref that carries a Graded delivery from a
private repo into a public repo.  This module reads a caller-supplied snapshot
of delivery branches and decides, deterministically, which refs may be pruned
because their delivery is already merged or was rejected.  Nothing is fetched
and no repository is opened: the plan depends only on the supplied data.

This is an informational planner.  It states objective facts and rule-based
outcomes about delivery refs and makes no judgement about any person, client,
reviewer or vendor.

Delivery records
----------------
:class:`DeliveryRecord` describes one delivery branch:

``ref``
    The delivery branch name.  It must start with ``delivery/``; an optional
    ``refs/heads/`` prefix is dropped, so ``refs/heads/delivery/alpha`` and
    ``delivery/alpha`` name the same branch.  Edges are trimmed and any
    whitespace or control character inside the ref is rejected, along with
    the characters git does not allow in a branch name.
``status``
    ``"merged"`` when the delivery landed on the base branch, ``"rejected"``
    when Graded rejected it, or ``"open"`` while it is still in review.  Text
    is case-folded and whitespace is collapsed; anything else is invalid.
``head_sha`` and ``base_sha``
    Optional lowercase hexadecimal object names.  A ``merged`` delivery is
    *contained* when ``head_sha`` is recorded and either ``base_sha`` is
    unrecorded (the caller asserts the merge) or both are equal.
``graded_verdict`` and ``reviewed_at``
    Optional objective notes (text and an ISO ``YYYY-MM-DD`` date) carried
    into the plan unchanged.
``protected``
    ``True`` when the ref must be kept for any status.
``tip_sha``
    The object name currently observed on the ref, when known.  For a
    ``rejected`` delivery whose reviewed ``head_sha`` differs from the observed
    ``tip_sha`` the branch has moved since review, so it is sent to
    ``needs_review`` instead of being pruned.

Planning
--------
Every record resolves to exactly one action, checked in this order:

1. ``open`` -> ``keep`` (``delivery_open``).
2. ``protected`` -> ``keep`` (``branch_protected``).
3. ``merged`` and contained -> ``prune`` (``merged_into_base``); ``merged``
   and not contained -> ``keep`` (``merge_not_contained``).
4. ``rejected`` with a recorded ``head_sha`` that differs from a recorded
   ``tip_sha`` -> ``needs_review`` (``rejected_tip_changed``); otherwise
   ``prune`` (``rejected_delivery``).

Decisions are ordered by ``ref`` (Unicode code-point order, which equals
byte-wise order for UTF-8).  Each decision is a fresh dictionary with keys
``ref``, ``status``, ``action``, ``reason``, ``head_sha``, ``base_sha``,
``graded_verdict``, ``reviewed_at``, ``protected`` and ``tip_sha``.
:func:`render_cleanup_plan` serializes a :class:`CleanupPlan` to deterministic
compact JSON text.

Malformed input raises :class:`TypeError` (wrong type) or :class:`ValueError`
(invalid value, duplicate ref, malformed ref or object name, unknown field).
Inputs are never mutated.
"""

from __future__ import annotations

import datetime as _dt
import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

__all__ = [
    "CLEANUP_PLAN_SCHEMA_VERSION",
    "DeliveryRecord",
    "CleanupPlan",
    "plan_delivery_branch_cleanup",
    "render_cleanup_plan",
]

CLEANUP_PLAN_SCHEMA_VERSION = 1

STATUS_MERGED = "merged"
STATUS_REJECTED = "rejected"
STATUS_OPEN = "open"
STATUSES = (STATUS_MERGED, STATUS_REJECTED, STATUS_OPEN)

ACTION_PRUNE = "prune"
ACTION_KEEP = "keep"
ACTION_NEEDS_REVIEW = "needs_review"
ACTIONS = (ACTION_PRUNE, ACTION_KEEP, ACTION_NEEDS_REVIEW)

_MAX_RECORDS = 100_000
_MAX_REF_CHARS = 240
_MAX_TEXT_CHARS = 2000
_DELIVERY_REF_PREFIX = "delivery/"
_MIN_SHA_CHARS = 4
_MAX_SHA_CHARS = 64
_SHA_RE = re.compile(r"[0-9a-f]{%d,%d}" % (_MIN_SHA_CHARS, _MAX_SHA_CHARS))
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
_BAD_REF_CHARS = frozenset(" ~^:?*[\\")
_RECORD_FIELDS = frozenset(
    {
        "ref",
        "branch",
        "name",
        "status",
        "head_sha",
        "base_sha",
        "graded_verdict",
        "reviewed_at",
        "protected",
        "tip_sha",
    }
)


def _text(value: Any, field: str, max_chars: int = _MAX_TEXT_CHARS) -> str:
    """Return ``value`` with runs of whitespace collapsed and edges trimmed.

    Tabs and newlines count as whitespace and are collapsed; other control
    characters are rejected.
    """

    if not isinstance(value, str):
        raise TypeError(f"{field} must be a string, got {type(value).__name__}")
    text = " ".join(value.split())
    if _CONTROL_RE.search(text):
        raise ValueError(f"{field} must not contain control characters")
    if not text:
        raise ValueError(f"{field} must not be blank")
    if len(text) > max_chars:
        raise ValueError(f"{field} must be at most {max_chars} characters")
    return text


def _optional_text(value: Any, field: str) -> str | None:
    return None if value is None else _text(value, field)


def _ref(value: Any, field: str = "ref") -> str:
    """Validate and normalize a delivery branch ref.

    An optional ``refs/heads/`` prefix is dropped, so ``refs/heads/delivery/a``
    and ``delivery/a`` name the same branch.  Whitespace and control
    characters anywhere in the ref are rejected.
    """

    if not isinstance(value, str):
        raise TypeError(f"{field} must be a string, got {type(value).__name__}")
    text = value.strip()
    if _CONTROL_RE.search(text):
        raise ValueError(f"{field} must not contain control characters")
    if not text:
        raise ValueError(f"{field} must not be blank")
    if len(text) > _MAX_REF_CHARS:
        raise ValueError(f"{field} must be at most {_MAX_REF_CHARS} characters")
    if text.startswith("refs/heads/"):
        text = text[len("refs/heads/") :]
    if not text.startswith(_DELIVERY_REF_PREFIX) or len(text) <= len(_DELIVERY_REF_PREFIX):
        raise ValueError(
            f"{field} must be a delivery branch starting with {_DELIVERY_REF_PREFIX!r}: {value!r}"
        )
    if text.endswith("/") or "//" in text or text.endswith(".") or text.endswith(".lock"):
        raise ValueError(f"{field} is not a well-formed branch ref: {value!r}")
    if ".." in text or "@{" in text or text == "@":
        raise ValueError(f"{field} is not a well-formed branch ref: {value!r}")
    if any(char in _BAD_REF_CHARS for char in text):
        raise ValueError(f"{field} contains a character not allowed in a ref: {value!r}")
    for segment in text.split("/"):
        if segment.startswith(".") or segment.endswith("."):
            raise ValueError(f"{field} has an invalid path segment: {value!r}")
    return text


def _sha(value: Any, field: str) -> str:
    """Validate a lowercase hexadecimal object name."""

    if isinstance(value, bool) or not isinstance(value, str):
        raise TypeError(f"{field} must be a hexadecimal string, got {type(value).__name__}")
    text = value.strip().lower()
    if not _SHA_RE.fullmatch(text):
        raise ValueError(f"{field} must be 4 to 64 hexadecimal characters: {value!r}")
    return text


def _optional_sha(value: Any, field: str) -> str | None:
    return None if value is None else _sha(value, field)


def _optional_date(value: Any, field: str) -> _dt.date | None:
    if value is None:
        return None
    if isinstance(value, _dt.datetime):
        raise TypeError(f"{field} must be a date, not a datetime")
    if isinstance(value, _dt.date):
        return value
    if isinstance(value, str):
        try:
            return _dt.date.fromisoformat(value.strip())
        except ValueError:
            raise ValueError(f"{field} must be an ISO date (YYYY-MM-DD): {value!r}") from None
    raise TypeError(f"{field} must be a date or ISO date string, got {type(value).__name__}")


def _status(value: Any) -> str:
    if not isinstance(value, str):
        raise TypeError(f"status must be a string, got {type(value).__name__}")
    text = " ".join(value.split()).lower()
    if text not in STATUSES:
        raise ValueError(f"status must be one of {', '.join(STATUSES)}: {value!r}")
    return text


def _flag(value: Any, field: str) -> bool:
    if not isinstance(value, bool):
        raise TypeError(f"{field} must be a boolean, got {type(value).__name__}")
    return value


@dataclass(frozen=True)
class DeliveryRecord:
    """One delivery branch observed in the client repository.

    See the module docstring for the meaning and validation of each field.
    Fields are validated and normalized on construction; inputs are never
    mutated.
    """

    ref: str
    status: str = STATUS_OPEN
    head_sha: str | None = None
    base_sha: str | None = None
    graded_verdict: str | None = None
    reviewed_at: _dt.date | None = None
    protected: bool = False
    tip_sha: str | None = None

    def __post_init__(self) -> None:
        set_field = object.__setattr__
        set_field(self, "ref", _ref(self.ref, "ref"))
        set_field(self, "status", _status(self.status))
        set_field(self, "head_sha", _optional_sha(self.head_sha, "head_sha"))
        set_field(self, "base_sha", _optional_sha(self.base_sha, "base_sha"))
        set_field(self, "graded_verdict", _optional_text(self.graded_verdict, "graded_verdict"))
        set_field(self, "reviewed_at", _optional_date(self.reviewed_at, "reviewed_at"))
        set_field(self, "protected", _flag(self.protected, "protected"))
        set_field(self, "tip_sha", _optional_sha(self.tip_sha, "tip_sha"))

    @property
    def is_contained(self) -> bool:
        """Whether a ``merged`` delivery's head is known to be in the base branch.

        Containment needs the reviewed ``head_sha``.  With a ``head_sha``
        recorded, the delivery is contained when no ``base_sha`` is recorded
        (the caller asserts the merge) or the two object names are equal.
        Without a ``head_sha`` there is nothing to confirm against, so the
        delivery is not contained.
        """

        if self.status != STATUS_MERGED:
            return False
        if self.head_sha is None:
            return False
        return self.base_sha is None or self.head_sha == self.base_sha

    def plan_action(self) -> tuple[str, str]:
        """Return the ``(action, reason)`` this record resolves to."""

        if self.status == STATUS_OPEN:
            return ACTION_KEEP, "delivery_open"
        if self.protected:
            return ACTION_KEEP, "branch_protected"
        if self.status == STATUS_MERGED:
            if self.is_contained:
                return ACTION_PRUNE, "merged_into_base"
            return ACTION_KEEP, "merge_not_contained"
        if (
            self.head_sha is not None
            and self.tip_sha is not None
            and self.head_sha != self.tip_sha
        ):
            return ACTION_NEEDS_REVIEW, "rejected_tip_changed"
        return ACTION_PRUNE, "rejected_delivery"

    def decision(self) -> dict[str, Any]:
        """Return this record's plan row as a fresh dictionary."""

        action, reason = self.plan_action()
        return {
            "ref": self.ref,
            "status": self.status,
            "action": action,
            "reason": reason,
            "head_sha": self.head_sha,
            "base_sha": self.base_sha,
            "graded_verdict": self.graded_verdict,
            "reviewed_at": None if self.reviewed_at is None else self.reviewed_at.isoformat(),
            "protected": self.protected,
            "tip_sha": self.tip_sha,
        }


@dataclass(frozen=True)
class CleanupPlan:
    """The deterministic outcome of planning cleanup for a set of deliveries.

    ``decisions`` holds one dictionary per record, ordered by ``ref``.
    ``prune``, ``keep`` and ``needs_review`` hold the refs per action, each
    sorted ascending with no duplicates, and ``counts`` maps every action in
    :data:`ACTIONS` to its number of refs.  The object is immutable; the
    dictionaries produced by :meth:`to_dict` are fresh copies.
    """

    decisions: tuple[dict[str, Any], ...]
    prune: tuple[str, ...]
    keep: tuple[str, ...]
    needs_review: tuple[str, ...]
    counts: dict[str, int]

    def to_dict(self) -> dict[str, Any]:
        """Return the JSON-friendly plan dictionary."""

        return {
            "schema_version": CLEANUP_PLAN_SCHEMA_VERSION,
            "informational_only": True,
            "ref_count": len(self.decisions),
            "counts": dict(self.counts),
            "prune": list(self.prune),
            "keep": list(self.keep),
            "needs_review": list(self.needs_review),
            "decisions": [dict(decision) for decision in self.decisions],
        }


def _record_from_mapping(raw: Mapping[str, Any], label: str) -> DeliveryRecord:
    for key in raw:
        if not isinstance(key, str):
            raise TypeError(f"{label} keys must be strings, got {type(key).__name__}")
    unknown = sorted(set(raw) - _RECORD_FIELDS)
    if unknown:
        raise ValueError(f"{label} has unknown field(s): {', '.join(unknown)}")
    ref_fields = [name for name in ("ref", "branch", "name") if name in raw]
    if len(ref_fields) > 1:
        raise ValueError(f"{label} must not set more than one of: ref, branch, name")
    if not ref_fields:
        raise ValueError(f"{label} must include a ref field")
    return DeliveryRecord(
        ref=raw[ref_fields[0]],
        status=raw.get("status", STATUS_OPEN),
        head_sha=raw.get("head_sha"),
        base_sha=raw.get("base_sha"),
        graded_verdict=raw.get("graded_verdict"),
        reviewed_at=raw.get("reviewed_at"),
        protected=raw.get("protected", False),
        tip_sha=raw.get("tip_sha"),
    )


def _coerce_record(item: Any, label: str) -> DeliveryRecord:
    if isinstance(item, DeliveryRecord):
        return item
    if isinstance(item, Mapping):
        return _record_from_mapping(item, label)
    raise TypeError(f"{label} must be a DeliveryRecord or mapping, got {type(item).__name__}")


def plan_delivery_branch_cleanup(records: Iterable[DeliveryRecord]) -> CleanupPlan:
    """Build the deterministic pruning plan for ``records``.

    ``records`` is an iterable of :class:`DeliveryRecord` or equivalent
    mappings (``branch`` or ``name`` may stand in for ``ref``).  Returns an
    immutable :class:`CleanupPlan` with decisions ordered by ``ref``.

    Raises :class:`TypeError` for malformed input and :class:`ValueError` for
    duplicate refs or invalid values.  Inputs are never mutated.
    """

    if isinstance(records, (Mapping, str, bytes, bytearray)) or not isinstance(records, Iterable):
        raise TypeError("records must be an iterable of DeliveryRecord")
    try:
        items = list(records)
    except TypeError:
        raise TypeError("records must be an iterable of DeliveryRecord") from None
    if len(items) > _MAX_RECORDS:
        raise ValueError(f"records must contain at most {_MAX_RECORDS} deliveries")

    by_ref: dict[str, DeliveryRecord] = {}
    for index, item in enumerate(items):
        record = _coerce_record(item, f"records[{index}]")
        if record.ref in by_ref:
            raise ValueError(f"duplicate delivery ref {record.ref!r}")
        by_ref[record.ref] = record

    prune: list[str] = []
    keep: list[str] = []
    needs_review: list[str] = []
    rows: list[dict[str, Any]] = []
    for ref in sorted(by_ref):
        decision = by_ref[ref].decision()
        rows.append(decision)
        if decision["action"] == ACTION_PRUNE:
            prune.append(ref)
        elif decision["action"] == ACTION_KEEP:
            keep.append(ref)
        else:
            needs_review.append(ref)

    counts = {action: 0 for action in ACTIONS}
    counts[ACTION_PRUNE] = len(prune)
    counts[ACTION_KEEP] = len(keep)
    counts[ACTION_NEEDS_REVIEW] = len(needs_review)

    return CleanupPlan(
        decisions=tuple(rows),
        prune=tuple(prune),
        keep=tuple(keep),
        needs_review=tuple(needs_review),
        counts=counts,
    )


def render_cleanup_plan(plan: CleanupPlan) -> str:
    """Render ``plan`` as deterministic, compact JSON text.

    Keys are sorted and separators are ``", "`` and ``": "`` with UTF-8 text
    and a single trailing newline, so the same plan always gives the same
    string.
    """

    if not isinstance(plan, CleanupPlan):
        raise TypeError(f"plan must be a CleanupPlan, got {type(plan).__name__}")
    return (
        json.dumps(plan.to_dict(), sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n"
    )
