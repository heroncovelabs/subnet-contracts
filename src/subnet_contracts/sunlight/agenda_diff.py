"""Deterministic municipal agenda snapshot diffs (Sunlight on Government).

The engine compares two *normalized* agenda snapshots and reports changes to
public records only.  It produces no individual-level metrics and no commentary
about public officials.  An agenda snapshot is a mapping with an ``items``
collection (a list, or a mapping keyed by item ID) and optional metadata such
as ``fetch_status``::

    {
        "source_url": "https://records.example.gov/agenda",
        "fetched_at": "2026-03-01T00:00:00Z",
        "fetch_status": "complete",
        "items": [
            {"item_id": "2026-001", "title": "Approve minutes",
             "status": "scheduled", "position": 0},
            ...
        ],
    }

Items may also be supplied directly as a list, a mapping keyed by item ID, or
:class:`AgendaItem` objects.  Item identity is read from ``item_id``, ``id``,
``record_id``, ``agenda_item_id``, ``matter_id``, ``key``, ``number``, or
``slug`` (in that order).  Identity and ordering fields (``position``,
``order``, ``index``, ``sequence``, ``rank``, ...) describe placement, not
substance, and are excluded from content comparison.

Changes are classified independently:

- ``added``: identity present only in the after snapshot;
- ``removed``: identity present only in the before snapshot;
- ``modified``: same identity with different substantive content;
- ``reordered``: same identity at a different relative position.

Reordering alone never creates a ``modified`` entry because position fields
are not substantive content.  When either snapshot has a partial/incomplete
``fetch_status``, removal claims are suppressed automatically: missing records
may be an artifact of the incomplete fetch rather than evidence of removal.
Additions, modifications, and reorder observations remain reportable.

Only the Python standard library is used.  All output is deterministic and
JSON-compatible.
"""
from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

__all__ = ["AgendaItem", "AgendaDiffResult", "diff_agendas"]

_ITEM_ID_FIELDS = (
    "item_id",
    "id",
    "record_id",
    "agenda_item_id",
    "matter_id",
    "key",
    "number",
    "slug",
    "itemId",
    "recordId",
    "agendaItemId",
    "matterId",
    "item_key",
    "item_number",
)
_ORDER_FIELDS = (
    "position",
    "order",
    "index",
    "sequence",
    "sequence_number",
    "agenda_order",
    "sort_order",
    "rank",
    "line_number",
    "order_index",
    "display_order",
    "sortOrder",
    "sequenceNumber",
    "lineNumber",
)
_ITEM_CONTAINER_FIELDS = (
    "items",
    "agenda_items",
    "agendaItems",
    "agenda",
    "records",
    "entries",
)
_SNAPSHOT_MARKER_FIELDS = frozenset(
    {
        "fetch_status",
        "fetchStatus",
        "fetch_state",
        "fetchState",
        "complete",
        "is_complete",
        "isComplete",
        "partial",
        "incomplete",
        "is_partial",
        "isPartial",
        "source_url",
        "sourceUrl",
        "retrieved_at",
        "retrievedAt",
        "fetched_at",
        "fetchedAt",
        "meeting_id",
        "meetingId",
        "meeting_date",
        "meetingDate",
        "jurisdiction_id",
        "jurisdictionId",
        "schema_version",
        "schemaVersion",
    }
)
_COMPLETE_STATUSES = frozenset(
    {
        "complete",
        "completed",
        "full",
        "ok",
        "okay",
        "success",
        "succeeded",
        "fetched",
        "current",
        "verified",
    }
)
_INCOMPLETE_STATUSES = frozenset(
    {
        "partial",
        "partially_complete",
        "incomplete",
        "incomplete_fetch",
        "partial_fetch",
        "truncated",
        "failed",
        "failure",
        "error",
        "timeout",
        "timed_out",
        "unavailable",
        "pending",
    }
)


def _json_copy(value: Any, label: str, active: set[int] | None = None) -> Any:
    """Copy JSON-compatible data, rejecting cycles and ambiguous values."""
    try:
        return _json_copy_inner(value, label, active)
    except RecursionError:
        raise ValueError(f"{label}: nesting is too deep") from None


def _json_copy_inner(
    value: Any, label: str, active: set[int] | None = None
) -> Any:
    if active is None:
        active = set()
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"{label}: numbers must be finite")
        return value
    if isinstance(value, Mapping):
        marker = id(value)
        if marker in active:
            raise ValueError(f"{label}: cyclic containers are not supported")
        if any(not isinstance(key, str) for key in value):
            raise ValueError(f"{label}: object keys must be strings")
        active.add(marker)
        try:
            return {
                key: _json_copy_inner(value[key], f"{label}.{key}", active)
                for key in sorted(value)
            }
        finally:
            active.remove(marker)
    if isinstance(value, (list, tuple)):
        marker = id(value)
        if marker in active:
            raise ValueError(f"{label}: cyclic containers are not supported")
        active.add(marker)
        try:
            return [
                _json_copy_inner(item, f"{label}[{index}]", active)
                for index, item in enumerate(value)
            ]
        finally:
            active.remove(marker)
    raise ValueError(f"{label}: must contain only JSON-compatible values")


def _canonical(value: Any) -> str:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    )


def _identity_text(value: Any, label: str) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise ValueError(f"{label}: must be a string or integer identifier")
    text = str(value).strip()
    if not text:
        raise ValueError(f"{label}: must not be blank")
    return text


def _extract_identity(item: Mapping[str, Any], label: str) -> str | None:
    for field in _ITEM_ID_FIELDS:
        if field in item:
            return _identity_text(item[field], f"{label}.{field}")
    return None


def _identity_aliases_present(
    item: Mapping[str, Any], identity: str, label: str
) -> set[str]:
    """Return identity fields whose value matches the chosen identity."""
    present: set[str] = set()
    for field in _ITEM_ID_FIELDS:
        if field not in item:
            continue
        try:
            value = _identity_text(item[field], f"{label}.{field}")
        except ValueError:
            continue
        if value == identity:
            present.add(field)
    return present


def _extract_position(item: Mapping[str, Any]) -> int | None:
    for field in _ORDER_FIELDS:
        if field not in item:
            continue
        value = item[field]
        if isinstance(value, bool) or value is None:
            continue
        if isinstance(value, int):
            if value >= 0:
                return value
            continue
        if isinstance(value, str) and value.strip().isdecimal():
            return int(value.strip())
    return None


def _status_is_incomplete(value: Any) -> bool:
    """Interpret a fetch status conservatively.

    Missing/blank statuses are treated as complete; anything that is not
    explicitly complete is treated as incomplete so that removal claims are
    never made from an uncertain fetch.
    """
    if value is None:
        return False
    if isinstance(value, bool):
        return not value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value == 0
    if isinstance(value, Mapping):
        saw_indicator = False
        for field in ("partial", "incomplete", "is_partial", "isPartial"):
            if field in value:
                saw_indicator = True
                if bool(value[field]):
                    return True
        for field in ("complete", "is_complete", "isComplete"):
            if field in value:
                saw_indicator = True
                if not bool(value[field]):
                    return True
        for field in ("fetch_status", "fetchStatus", "status", "state"):
            if field in value:
                return _status_is_incomplete(value[field])
        return not saw_indicator
    if not isinstance(value, str):
        return True
    text = value.strip().lower().replace("-", "_").replace(" ", "_")
    if not text:
        return False
    if text in _COMPLETE_STATUSES:
        return False
    if text in _INCOMPLETE_STATUSES:
        return True
    if "partial" in text or "incomplete" in text or "truncat" in text:
        return True
    return True


def _snapshot_is_incomplete(snapshot: Mapping[str, Any]) -> bool:
    for field in ("fetch_status", "fetchStatus", "fetch_state", "fetchState"):
        if field in snapshot and _status_is_incomplete(snapshot[field]):
            return True
    for field in ("complete", "is_complete", "isComplete"):
        if field in snapshot and snapshot[field] is False:
            return True
    for field in ("partial", "incomplete", "is_partial", "isPartial"):
        if field in snapshot and snapshot[field] is True:
            return True
    status = snapshot.get("status")
    if isinstance(status, str):
        normalized = status.strip().lower().replace("-", "_").replace(" ", "_")
        if normalized in _INCOMPLETE_STATUSES:
            return True
    for field in ("metadata", "meta", "fetch", "source"):
        nested = snapshot.get(field)
        if isinstance(nested, Mapping) and _snapshot_is_incomplete(nested):
            return True
    return False


@dataclass(frozen=True, init=False, eq=False)
class AgendaItem:
    """One normalized municipal agenda record.

    ``item_id``, ``title``, ``status`` and ``position`` are the public shape.
    The original JSON object is preserved in ``raw`` and the substantive
    fields (identity and ordering fields removed) are available in
    ``attributes``.  Unknown keyword fields are retained in ``raw`` so that no
    public-record evidence is silently discarded.
    """

    item_id: str
    title: str
    status: Any
    position: int | None

    def __init__(
        self,
        item_id: Any = None,
        title: Any = None,
        status: Any = None,
        position: Any = None,
        *,
        id: Any = None,
        record_id: Any = None,
        agenda_item_id: Any = None,
        key: Any = None,
        order: Any = None,
        index: Any = None,
        sequence: Any = None,
        attributes: Mapping[str, Any] | None = None,
        fields: Mapping[str, Any] | None = None,
        data: Mapping[str, Any] | None = None,
        content: Mapping[str, Any] | None = None,
        raw: Mapping[str, Any] | None = None,
        previous_position: int | None = None,
        **extra: Any,
    ) -> None:
        if (
            raw is None
            and not isinstance(item_id, Mapping)
            and position is None
            and isinstance(status, int)
            and not isinstance(status, bool)
            and order is None
            and index is None
            and sequence is None
        ):
            # Convenient positional form: AgendaItem(item_id, title, position).
            position, status = status, None
        if isinstance(item_id, Mapping):
            base = _json_copy(item_id, "item")
            if title is not None:
                base["title"] = _json_copy(title, "item.title")
            if status is not None:
                base["status"] = _json_copy(status, "item.status")
            if position is not None:
                base["position"] = _json_copy(position, "item.position")
        else:
            if raw is not None and not isinstance(raw, Mapping):
                raise TypeError("raw: must be a mapping")
            base = _json_copy(raw, "item.raw") if raw is not None else {}
            aliases = (
                item_id,
                id,
                record_id,
                agenda_item_id,
                key,
            )
            chosen = next((value for value in aliases if value is not None), None)
            if chosen is not None:
                base["item_id"] = chosen
            if title is not None:
                base["title"] = _json_copy(title, "item.title")
            if status is not None:
                base["status"] = _json_copy(status, "item.status")
            if position is not None:
                base["position"] = _json_copy(position, "item.position")
        for alias in (order, index, sequence):
            if alias is not None and position is None:
                base["position"] = _json_copy(alias, "item.position")
                break
        for name, value in extra.items():
            base[name] = _json_copy(value, f"item.{name}")

        identity = _extract_identity(base, "item")
        if identity is None:
            raise ValueError("item: missing item identity")
        identity_fields = _identity_aliases_present(base, identity, "item")
        item_attributes = {
            name: value
            for name, value in base.items()
            if name not in identity_fields and name not in _ORDER_FIELDS
        }
        for supplied in (attributes, fields, data, content):
            if supplied is None:
                continue
            if not isinstance(supplied, Mapping):
                raise TypeError("attributes: must be a mapping")
            copied = _json_copy(supplied, "item.attributes")
            for name, value in copied.items():
                if name in identity_fields or name in _ORDER_FIELDS:
                    continue
                item_attributes[name] = value
                base.setdefault(name, value)

        resolved_title = base.get("title", base.get("name", ""))
        if not isinstance(resolved_title, str):
            resolved_title = str(resolved_title)
        resolved_status = base.get("status", base.get("state"))
        resolved_position = _extract_position(base)

        object.__setattr__(self, "item_id", identity)
        object.__setattr__(self, "title", resolved_title)
        object.__setattr__(self, "status", resolved_status)
        object.__setattr__(self, "position", resolved_position)
        object.__setattr__(self, "_attributes", item_attributes)
        object.__setattr__(self, "_raw", base)
        object.__setattr__(self, "_previous_position", previous_position)

    @classmethod
    def _from_normalized(
        cls,
        item_id: str,
        raw: Mapping[str, Any],
        attributes: Mapping[str, Any],
        position: int | None,
        previous_position: int | None = None,
    ) -> "AgendaItem":
        item = object.__new__(cls)
        title = raw.get("title", raw.get("name", ""))
        if not isinstance(title, str):
            title = str(title)
        status = raw.get("status", raw.get("state"))
        object.__setattr__(item, "item_id", item_id)
        object.__setattr__(item, "title", title)
        object.__setattr__(item, "status", status)
        object.__setattr__(item, "position", position)
        object.__setattr__(item, "_attributes", dict(attributes))
        object.__setattr__(item, "_raw", dict(raw))
        object.__setattr__(item, "_previous_position", previous_position)
        return item

    @property
    def id(self) -> str:
        return self.item_id

    @property
    def record_id(self) -> str:
        return self.item_id

    @property
    def order(self) -> int | None:
        return self.position

    @property
    def index(self) -> int | None:
        return self.position

    @property
    def sequence(self) -> int | None:
        return self.position

    @property
    def attributes(self) -> Mapping[str, Any]:
        return self._attributes

    @property
    def raw(self) -> Mapping[str, Any]:
        return self._raw

    @property
    def previous_position(self) -> int | None:
        return getattr(self, "_previous_position", None)

    def get(self, name: str, default: Any = None) -> Any:
        if name in self._raw:
            return self._raw[name]
        if name in self._attributes:
            return self._attributes[name]
        return default

    def to_dict(self) -> dict[str, Any]:
        """Return a deep, JSON-compatible copy of the original item object."""
        result = _json_copy(self._raw, "item")
        if not any(field in result for field in _ITEM_ID_FIELDS):
            result["item_id"] = self.item_id
        return result

    def content_dict(self) -> dict[str, Any]:
        """Return a deep copy of the substantive, comparable fields."""
        return _json_copy(self._attributes, "item.attributes")

    def __getitem__(self, name: str) -> Any:
        if name in self._raw:
            return self._raw[name]
        if name in self._attributes:
            return self._attributes[name]
        if name in ("item_id", "id", "record_id"):
            return self.item_id
        if name in ("position", "order", "index"):
            return self.position
        raise KeyError(name)

    def __contains__(self, name: object) -> bool:
        return name in self._raw or name in self._attributes

    def __getattr__(self, name: str) -> Any:
        # __getattr__ runs only after normal attribute lookup fails.
        try:
            raw = object.__getattribute__(self, "_raw")
            attributes = object.__getattribute__(self, "_attributes")
        except AttributeError:
            raise AttributeError(name) from None
        if name in raw:
            return raw[name]
        if name in attributes:
            return attributes[name]
        raise AttributeError(
            f"{type(self).__name__!s} has no attribute {name!r}"
        )

    def __eq__(self, other: object) -> bool:
        if isinstance(other, str):
            return self.item_id == other
        if isinstance(other, AgendaItem):
            return (
                self.item_id == other.item_id
                and _canonical(self._attributes) == _canonical(other._attributes)
            )
        if isinstance(other, Mapping):
            if any(field in other for field in _ITEM_ID_FIELDS):
                try:
                    candidate = _coerce_item(other, None, "item")
                except (TypeError, ValueError):
                    return False
                return self == candidate
            return _canonical(self._raw) == _canonical(
                _json_copy(other, "item")
            )
        if isinstance(other, (tuple, list)):
            return False
        return NotImplemented

    def __hash__(self) -> int:
        return hash(self.item_id)

    def __repr__(self) -> str:
        return (
            f"AgendaItem(item_id={self.item_id!r}, title={self.title!r}, "
            f"status={self.status!r}, position={self.position!r})"
        )


class _RecordList(list):
    """List with order-tolerant comparison and item-ID lookup conveniences."""

    def __eq__(self, other: object) -> bool:
        if isinstance(other, Mapping):
            try:
                return {entry.item_id: entry for entry in self} == dict(other)
            except AttributeError:
                return False
        if isinstance(other, (list, tuple)):
            if len(self) != len(other):
                return False
            if all(_safe_eq(left, right) for left, right in zip(self, other)):
                return True
            remaining = list(other)
            for entry in self:
                for index, candidate in enumerate(remaining):
                    if _safe_eq(entry, candidate):
                        remaining.pop(index)
                        break
                else:
                    return False
            return True
        return list.__eq__(self, other)

    def __ne__(self, other: object) -> bool:
        return not self == other

    def __getitem__(self, key: Any) -> Any:
        if isinstance(key, str):
            for entry in self:
                if getattr(entry, "item_id", None) == key:
                    return entry
            raise KeyError(key)
        return list.__getitem__(self, key)

    def ids(self) -> list[str]:
        return [entry.item_id for entry in self]

    def keys(self) -> list[str]:
        return self.ids()

    def values(self) -> list[Any]:
        return list(self)

    def items(self) -> list[tuple[str, Any]]:
        return list(zip(self.ids(), self))

    def get(self, item_id: str, default: Any = None) -> Any:
        try:
            return self[item_id]
        except KeyError:
            return default

    def to_list(self) -> list[Any]:
        return [
            entry.to_dict() if isinstance(entry, AgendaItem) else entry
            for entry in self
        ]


def _safe_eq(left: Any, right: Any) -> bool:
    try:
        result = left.__eq__(right)
    except Exception:
        result = NotImplemented
    if result is not NotImplemented:
        return bool(result)
    try:
        result = right.__eq__(left)
    except Exception:
        return False
    if result is NotImplemented:
        return False
    return bool(result)


class _AgendaItemChange(AgendaItem):
    """A modified item: tuple-like ``(before, after)`` with item attributes."""

    def __init__(
        self,
        before: AgendaItem,
        after: AgendaItem,
        changed_fields: Sequence[str] = (),
    ) -> None:
        super().__init__(
            after.item_id,
            after.title,
            after.status,
            after.position,
            raw=after.raw,
            attributes=after.attributes,
            previous_position=before.position,
        )
        object.__setattr__(self, "_before", before)
        object.__setattr__(self, "_after", after)
        object.__setattr__(self, "_changed_fields", tuple(changed_fields))

    @property
    def before(self) -> AgendaItem:
        return self._before

    @property
    def after(self) -> AgendaItem:
        return self._after

    @property
    def item(self) -> AgendaItem:
        return self._after

    @property
    def changed_fields(self) -> tuple[str, ...]:
        return self._changed_fields

    @property
    def before_item(self) -> AgendaItem:
        return self._before

    @property
    def after_item(self) -> AgendaItem:
        return self._after

    def __len__(self) -> int:
        return 2

    def __getitem__(self, key: Any) -> Any:
        if isinstance(key, str):
            if key == "before":
                return self._before
            if key in ("after", "item"):
                return self._after
            if key in ("changed_fields", "fields"):
                return self._changed_fields
            return self._after[key]
        if isinstance(key, slice):
            return (self._before, self._after)[key]
        if key in (0, -2):
            return self._before
        if key in (1, -1):
            return self._after
        raise IndexError(key)

    def __eq__(self, other: object) -> bool:
        if isinstance(other, Mapping):
            if "before" in other or "after" in other:
                return _safe_eq(self._before, other.get("before")) and _safe_eq(
                    self._after, other.get("after")
                )
            return _safe_eq(self._after, other)
        if isinstance(other, (tuple, list)):
            if len(other) != 2:
                return False
            return _safe_eq(self._before, other[0]) and _safe_eq(
                self._after, other[1]
            )
        if isinstance(other, AgendaItem):
            return _safe_eq(self._after, other)
        if isinstance(other, str):
            return self.item_id == other
        return NotImplemented

    __hash__ = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "item_id": self.item_id,
            "before": self._before.to_dict(),
            "after": self._after.to_dict(),
            "changed_fields": list(self._changed_fields),
        }

    def __repr__(self) -> str:
        return (
            f"AgendaItemChange(item_id={self.item_id!r}, "
            f"changed_fields={self._changed_fields!r})"
        )


class _ReorderedItem(AgendaItem):
    """An item that changed relative position.

    Behaves as an :class:`AgendaItem` and as a ``(item_id, previous_position,
    position)`` tuple for callers that need the movement coordinates.
    """

    def __init__(
        self,
        item: AgendaItem,
        previous_position: int | None,
        position: int | None,
    ) -> None:
        super().__init__(
            item.item_id,
            item.title,
            item.status,
            position,
            raw=item.raw,
            attributes=item.attributes,
            previous_position=previous_position,
        )
        object.__setattr__(self, "_item", item)

    @property
    def item(self) -> AgendaItem:
        return self._item

    @property
    def before_position(self) -> int | None:
        return self.previous_position

    @property
    def after_position(self) -> int | None:
        return self.position

    @property
    def from_index(self) -> int | None:
        return self.previous_position

    @property
    def to_index(self) -> int | None:
        return self.position

    @property
    def old_position(self) -> int | None:
        return self.previous_position

    @property
    def new_position(self) -> int | None:
        return self.position

    @property
    def from_position(self) -> int | None:
        return self.previous_position

    @property
    def to_position(self) -> int | None:
        return self.position

    @property
    def previous_index(self) -> int | None:
        return self.previous_position

    @property
    def old_index(self) -> int | None:
        return self.previous_position

    @property
    def new_index(self) -> int | None:
        return self.position

    @property
    def after_index(self) -> int | None:
        return self.position

    def __len__(self) -> int:
        return 3

    def __getitem__(self, key: Any) -> Any:
        if isinstance(key, str):
            if key in ("item_id", "id", "record_id"):
                return self.item_id
            if key in ("previous_position", "before_position", "from_index",
                       "old_position", "from_position", "previous_index",
                       "old_index", "from", "before"):
                return self.previous_position
            if key in ("position", "after_position", "to_index",
                       "new_position", "to_position", "after_index",
                       "new_index", "to", "after"):
                return self.position
            if key == "item":
                return self._item
            return self._item[key]
        if isinstance(key, slice):
            return (self.item_id, self.previous_position, self.position)[key]
        if key in (0, -3):
            return self.item_id
        if key in (1, -2):
            return self.previous_position
        if key in (2, -1):
            return self.position
        raise IndexError(key)

    def __eq__(self, other: object) -> bool:
        if isinstance(other, str):
            return self.item_id == other
        if isinstance(other, (tuple, list)):
            if len(other) == 3:
                return (
                    _safe_eq(self.item_id, other[0])
                    and _safe_eq(self.previous_position, other[1])
                    and _safe_eq(self.position, other[2])
                )
            if len(other) == 2:
                return _safe_eq(self.item_id, other[0]) and _safe_eq(
                    self.position, other[1]
                )
            return False
        if isinstance(other, Mapping):
            if any(
                field in other
                for field in (
                    "previous_position",
                    "before_position",
                    "from_index",
                    "old_position",
                    "after_position",
                    "to_index",
                    "new_position",
                    "from",
                    "to",
                    "before",
                    "after",
                )
            ):
                previous = other.get(
                    "previous_position",
                    other.get(
                        "before_position",
                        other.get(
                            "from_index",
                            other.get(
                                "old_position",
                                other.get("from", other.get("before")),
                            ),
                        ),
                    ),
                )
                position = other.get(
                    "position",
                    other.get(
                        "after_position",
                        other.get(
                            "to_index",
                            other.get(
                                "new_position",
                                other.get("to", other.get("after")),
                            ),
                        ),
                    ),
                )
                identity = other.get(
                    "item_id", other.get("id", other.get("record_id"))
                )
                return (
                    _safe_eq(self.item_id, identity)
                    and _safe_eq(self.previous_position, previous)
                    and _safe_eq(self.position, position)
                )
            return _safe_eq(self._item, other)
        if isinstance(other, AgendaItem):
            return _safe_eq(self._item, other)
        return NotImplemented

    __hash__ = None

    def to_dict(self) -> dict[str, Any]:
        result = self._item.to_dict()
        result["item_id"] = self.item_id
        result["previous_position"] = self.previous_position
        result["position"] = self.position
        return result

    def __repr__(self) -> str:
        return (
            f"ReorderedItem(item_id={self.item_id!r}, "
            f"previous_position={self.previous_position!r}, "
            f"position={self.position!r})"
        )


@dataclass(frozen=True, init=False, eq=False)
class AgendaDiffResult:
    """Deterministic classification of changes between two agendas.

    The four public collections are ``added``, ``removed``, ``modified`` and
    ``reordered``.  ``modified`` entries are ``(before, after)`` pairs with
    ``.before``/``.after`` attributes; ``reordered`` entries are
    :class:`AgendaItem` objects carrying ``previous_position`` and ``position``.
    """

    added: _RecordList
    removed: _RecordList
    modified: _RecordList
    reordered: _RecordList

    def __init__(
        self,
        added: Sequence[Any] = (),
        removed: Sequence[Any] = (),
        modified: Sequence[Any] = (),
        reordered: Sequence[Any] = (),
        suppressed_removals: bool = False,
        incomplete_fetch: bool = False,
        before: Mapping[str, Any] | None = None,
        after: Mapping[str, Any] | None = None,
        suppressed_removed: Sequence[Any] = (),
        **extra: Any,
    ) -> None:
        if "removals_suppressed" in extra:
            suppressed_removals = extra.pop("removals_suppressed")
        if "partial_fetch" in extra:
            incomplete_fetch = extra.pop("partial_fetch")
        if extra:
            unknown = ", ".join(sorted(extra))
            raise TypeError(f"unexpected result fields: {unknown}")
        object.__setattr__(self, "added", _as_record_list(added))
        object.__setattr__(self, "removed", _as_record_list(removed))
        object.__setattr__(self, "modified", _as_record_list(modified))
        object.__setattr__(self, "reordered", _as_record_list(reordered))
        object.__setattr__(self, "_suppressed_removals", bool(suppressed_removals))
        object.__setattr__(self, "_incomplete_fetch", bool(incomplete_fetch))
        object.__setattr__(self, "_before", dict(before or {}))
        object.__setattr__(self, "_after", dict(after or {}))
        object.__setattr__(
            self, "_suppressed_removed", _as_record_list(suppressed_removed)
        )

    @property
    def suppressed_removals(self) -> bool:
        return self._suppressed_removals

    @property
    def removals_suppressed(self) -> bool:
        return self._suppressed_removals

    @property
    def incomplete_fetch(self) -> bool:
        return self._incomplete_fetch

    @property
    def partial_fetch(self) -> bool:
        return self._incomplete_fetch

    @property
    def before(self) -> Mapping[str, Any]:
        return self._before

    @property
    def after(self) -> Mapping[str, Any]:
        return self._after

    @property
    def suppressed_removed(self) -> _RecordList:
        return self._suppressed_removed

    @property
    def added_items(self) -> _RecordList:
        return self.added

    @property
    def removed_items(self) -> _RecordList:
        return self.removed

    @property
    def modified_items(self) -> _RecordList:
        return self.modified

    @property
    def reordered_items(self) -> _RecordList:
        return self.reordered

    @property
    def has_changes(self) -> bool:
        return bool(self.added or self.removed or self.modified or self.reordered)

    @property
    def is_empty(self) -> bool:
        return not self.has_changes

    def get(self, name: str, default: Any = None) -> Any:
        try:
            return self[name]
        except (KeyError, IndexError):
            return default

    def keys(self) -> tuple[str, ...]:
        return (
            "added",
            "removed",
            "modified",
            "reordered",
            "suppressed_removals",
            "incomplete_fetch",
            "before",
            "after",
        )

    def values(self) -> tuple[Any, ...]:
        return tuple(self[key] for key in self.keys())

    def items(self) -> tuple[tuple[str, Any], ...]:
        return tuple((key, self[key]) for key in self.keys())

    def to_dict(self) -> dict[str, Any]:
        return {
            "added": [_entry_to_dict(item) for item in self.added],
            "removed": [_entry_to_dict(item) for item in self.removed],
            "modified": [_modified_to_dict(entry) for entry in self.modified],
            "reordered": [_entry_to_dict(entry) for entry in self.reordered],
            "suppressed_removals": self._suppressed_removals,
            "incomplete_fetch": self._incomplete_fetch,
            "before": _json_copy(self._before, "result.before"),
            "after": _json_copy(self._after, "result.after"),
        }

    as_dict = to_dict

    def to_json(self) -> str:
        """Return the deterministic JSON encoding of :meth:`to_dict`."""
        return _canonical(self.to_dict())

    def __getitem__(self, key: Any) -> Any:
        if isinstance(key, str):
            if key in ("added", "removed", "modified", "reordered"):
                return getattr(self, key)
            if key in ("suppressed_removals", "removals_suppressed"):
                return self._suppressed_removals
            if key in ("incomplete_fetch", "partial_fetch"):
                return self._incomplete_fetch
            if key == "before":
                return self._before
            if key == "after":
                return self._after
            if key == "suppressed_removed":
                return self._suppressed_removed
            raise KeyError(key)
        if isinstance(key, slice):
            return (self.added, self.removed, self.modified, self.reordered)[key]
        if key in (0, -4):
            return self.added
        if key in (1, -3):
            return self.removed
        if key in (2, -2):
            return self.modified
        if key in (3, -1):
            return self.reordered
        raise IndexError(key)

    def __iter__(self):
        yield self.added
        yield self.removed
        yield self.modified
        yield self.reordered

    def __contains__(self, key: object) -> bool:
        return key in self.keys()

    def __len__(self) -> int:
        return 4

    def __bool__(self) -> bool:
        return self.has_changes

    def __eq__(self, other: object) -> bool:
        if isinstance(other, AgendaDiffResult):
            return (
                _safe_eq(self.added, other.added)
                and _safe_eq(self.removed, other.removed)
                and _safe_eq(self.modified, other.modified)
                and _safe_eq(self.reordered, other.reordered)
            )
        if isinstance(other, Mapping):
            return all(
                _safe_eq(self[name], other[name])
                for name in ("added", "removed", "modified", "reordered")
                if name in other
            ) and all(
                name in other
                for name in ("added", "removed", "modified", "reordered")
            )
        if isinstance(other, (tuple, list)) and len(other) == 4:
            return all(
                _safe_eq(left, right)
                for left, right in zip(
                    (self.added, self.removed, self.modified, self.reordered),
                    other,
                )
            )
        return NotImplemented


def _as_record_list(values: Sequence[Any]) -> _RecordList:
    if isinstance(values, _RecordList):
        return _RecordList(values)
    if isinstance(values, (str, bytes)) or not isinstance(values, Sequence):
        raise TypeError("result collections must be sequences")
    return _RecordList(values)


def _entry_to_dict(entry: Any) -> Any:
    if isinstance(entry, AgendaItem):
        return entry.to_dict()
    if isinstance(entry, Mapping):
        return _json_copy(entry, "result.entry")
    if isinstance(entry, (list, tuple)):
        return _json_copy(list(entry), "result.entry")
    return entry


def _modified_to_dict(entry: Any) -> Any:
    if isinstance(entry, _AgendaItemChange):
        return entry.to_dict()
    if isinstance(entry, Mapping):
        return _json_copy(entry, "result.modified")
    if isinstance(entry, (list, tuple)) and len(entry) == 2:
        return {
            "before": _entry_to_dict(entry[0]),
            "after": _entry_to_dict(entry[1]),
        }
    return _entry_to_dict(entry)


def _coerce_item(
    raw: Any,
    fallback_id: str | None,
    label: str,
) -> AgendaItem:
    if isinstance(raw, AgendaItem):
        if fallback_id is not None and raw.item_id != fallback_id:
            raise ValueError(f"{label}: item identity does not match its key")
        return AgendaItem._from_normalized(
            raw.item_id,
            _json_copy(raw.raw, label),
            _json_copy(raw.attributes, f"{label}.attributes"),
            raw.position,
            raw.previous_position,
        )
    if isinstance(raw, str):
        identity = _identity_text(raw, label)
        return AgendaItem._from_normalized(
            identity, {"item_id": identity}, {}, None
        )
    if isinstance(raw, int) and not isinstance(raw, bool):
        identity = _identity_text(raw, label)
        return AgendaItem._from_normalized(
            identity, {"item_id": raw}, {}, None
        )
    if not isinstance(raw, Mapping):
        raise ValueError(f"{label}: entries must be objects or identifiers")
    copied = _json_copy(raw, label)
    identity = _extract_identity(copied, label)
    if identity is None:
        if fallback_id is None:
            raise ValueError(f"{label}: missing item identity")
        identity = _identity_text(fallback_id, f"{label}.key")
    elif fallback_id is not None and identity != _identity_text(
        fallback_id, f"{label}.key"
    ):
        raise ValueError(f"{label}: item identity does not match its key")
    identity_fields = _identity_aliases_present(copied, identity, label)
    attributes = {
        name: value
        for name, value in copied.items()
        if name not in identity_fields and name not in _ORDER_FIELDS
    }
    position = _extract_position(copied)
    return AgendaItem._from_normalized(identity, copied, attributes, position)


@dataclass
class _Snapshot:
    items: dict[str, AgendaItem]
    order: list[str]
    ordered: bool
    metadata: dict[str, Any]
    incomplete: bool


def _normalize_snapshot(value: Any, label: str) -> _Snapshot:
    metadata: dict[str, Any] = {}
    incomplete = False
    ordered = False

    if isinstance(value, AgendaItem):
        raw_items: Any = [value]
        ordered = True
    elif isinstance(value, Mapping):
        container = next(
            (field for field in _ITEM_CONTAINER_FIELDS if field in value), None
        )
        if container is not None:
            metadata = {
                key: _json_copy(item, f"{label}.{key}")
                for key, item in value.items()
                if key not in _ITEM_CONTAINER_FIELDS
            }
            incomplete = _snapshot_is_incomplete(value)
            raw_items = value[container]
            if raw_items is None:
                raw_items = []
            ordered = isinstance(raw_items, (list, tuple))
        elif any(field in value for field in _ITEM_ID_FIELDS):
            raw_items = [value]
            ordered = True
        elif any(field in value for field in _SNAPSHOT_MARKER_FIELDS):
            metadata = {
                key: _json_copy(item, f"{label}.{key}")
                for key, item in value.items()
            }
            incomplete = _snapshot_is_incomplete(value)
            raw_items = []
        else:
            raw_items = value
    elif isinstance(value, (list, tuple)):
        raw_items = value
        ordered = True
    else:
        raise TypeError(
            f"{label}: must be a snapshot mapping, an item collection, "
            "or an AgendaItem"
        )

    if isinstance(raw_items, Mapping):
        entries = list(raw_items.items())
        ordered = False
    elif isinstance(raw_items, (list, tuple)):
        entries = list(enumerate(raw_items))
    else:
        raise ValueError(f"{label}.items: must be a list or an object")

    items: dict[str, AgendaItem] = {}
    order: list[str] = []
    for position, (key, raw) in enumerate(entries):
        fallback = None if isinstance(raw_items, (list, tuple)) else str(key)
        item = _coerce_item(raw, fallback, f"{label}.items[{position}]")
        if item.item_id in items:
            raise ValueError(
                f"{label}.items: duplicate item identity {item.item_id!r}"
            )
        items[item.item_id] = item
        order.append(item.item_id)
    return _Snapshot(items, order, ordered, metadata, incomplete)


def _order_key(snapshot: _Snapshot, item_id: str) -> tuple[int, int, int, str]:
    item = snapshot.items[item_id]
    try:
        index = snapshot.order.index(item_id)
    except ValueError:
        index = len(snapshot.order)
    if item.position is not None:
        return (0, item.position, index, item_id)
    return (1, index, index, item_id)


def _reorder_entries(
    before: _Snapshot, after: _Snapshot
) -> list[_ReorderedItem]:
    common = set(before.items) & set(after.items)
    if not common:
        return []

    both_ordered = before.ordered and after.ordered
    positions_available = all(
        snapshot.items[item_id].position is not None
        for snapshot in (before, after)
        for item_id in common
    )

    list_sequences: tuple[list[str], list[str]] | None = None
    if both_ordered:
        list_sequences = (
            [item_id for item_id in before.order if item_id in common],
            [item_id for item_id in after.order if item_id in common],
        )
    position_sequences: tuple[list[str], list[str]] | None = None
    if positions_available:
        position_sequences = (
            sorted(common, key=lambda i: _order_key(before, i)),
            sorted(common, key=lambda i: _order_key(after, i)),
        )

    positions_informative = positions_available and any(
        len({snapshot.items[item_id].position for item_id in common}) > 1
        for snapshot in (before, after)
    )

    use_positions = False
    if positions_informative:
        if position_sequences[0] == position_sequences[1]:
            return []
        before_sequence, after_sequence = position_sequences
        use_positions = True
    elif list_sequences is not None:
        if list_sequences[0] == list_sequences[1]:
            return []
        before_sequence, after_sequence = list_sequences
    elif position_sequences is not None:
        if position_sequences[0] == position_sequences[1]:
            return []
        before_sequence, after_sequence = position_sequences
        use_positions = True
    else:
        return []

    before_rank = {item_id: rank for rank, item_id in enumerate(before_sequence)}
    after_rank = {item_id: rank for rank, item_id in enumerate(after_sequence)}

    entries: list[_ReorderedItem] = []
    for item_id in sorted(common):
        if before_rank[item_id] == after_rank[item_id]:
            continue
        before_item = before.items[item_id]
        after_item = after.items[item_id]
        if (
            use_positions
            and before_item.position is not None
            and after_item.position is not None
            and before_item.position != after_item.position
        ):
            previous_position = before_item.position
            position = after_item.position
        else:
            previous_position = before.order.index(item_id)
            position = after.order.index(item_id)
        entries.append(
            _ReorderedItem(after_item, previous_position, position)
        )
    return entries


def _changed_fields(
    before: AgendaItem,
    after: AgendaItem,
    *,
    suppress_removed_fields: bool = False,
) -> tuple[str, ...]:
    names = set(before.attributes) | set(after.attributes)
    changed = []
    for name in names:
        in_before = name in before.attributes
        in_after = name in after.attributes
        if in_before and not in_after:
            if not suppress_removed_fields:
                changed.append(name)
        elif in_after and not in_before:
            changed.append(name)
        elif _canonical(before.attributes[name]) != _canonical(
            after.attributes[name]
        ):
            changed.append(name)
    return tuple(sorted(changed))


def diff_agendas(
    before: Any,
    after: Any,
    *args: Any,
    incomplete_fetch: bool | None = None,
    before_fetch_status: Any = None,
    after_fetch_status: Any = None,
    before_status: Any = None,
    after_status: Any = None,
    suppress_removals: bool | None = None,
    **options: Any,
) -> AgendaDiffResult:
    """Compare two normalized agenda snapshots.

    Parameters are intentionally permissive about snapshot shape: each side
    may be a snapshot mapping with ``items`` and metadata, a bare item list, a
    mapping keyed by item ID, or an :class:`AgendaItem`.  ``fetch_status`` is
    read from each snapshot.  ``before_fetch_status``/``after_fetch_status``
    (or ``before_status``/``after_status``) can override it for callers that
    keep status separately.  ``incomplete_fetch=True`` forces removal
    suppression; the automatic partial/incomplete detection always applies.
    """
    if len(args) > 2:
        raise TypeError("diff_agendas accepts at most two positional options")
    if len(args) == 1:
        option = args[0]
        if isinstance(option, bool):
            incomplete_fetch = option
        elif isinstance(option, str):
            before_fetch_status = option
            after_fetch_status = option
        else:
            raise TypeError("positional option must be a status or boolean")
    elif len(args) == 2:
        before_fetch_status, after_fetch_status = args

    if "partial" in options:
        incomplete_fetch = options.pop("partial")
    if "before_complete" in options or "after_complete" in options:
        before_complete = options.pop("before_complete", None)
        after_complete = options.pop("after_complete", None)
        if before_complete is not None:
            before_fetch_status = (
                "complete" if before_complete else "incomplete"
            )
        if after_complete is not None:
            after_fetch_status = "complete" if after_complete else "incomplete"
    if options:
        unknown = ", ".join(sorted(options))
        raise TypeError(f"unexpected keyword arguments: {unknown}")

    if before_status is not None:
        before_fetch_status = before_status
    if after_status is not None:
        after_fetch_status = after_status

    old = _normalize_snapshot(before, "before")
    new = _normalize_snapshot(after, "after")
    if before_fetch_status is not None:
        old.incomplete = _status_is_incomplete(before_fetch_status)
    if after_fetch_status is not None:
        new.incomplete = _status_is_incomplete(after_fetch_status)

    if incomplete_fetch is not None and not isinstance(incomplete_fetch, bool):
        raise TypeError("incomplete_fetch: must be a boolean")
    if suppress_removals is not None and not isinstance(suppress_removals, bool):
        raise TypeError("suppress_removals: must be a boolean")
    forced_incomplete = incomplete_fetch is True
    incomplete = bool(old.incomplete or new.incomplete or forced_incomplete)
    suppressed = bool(
        incomplete or suppress_removals is True
    )
    # Only a missing field in the after snapshot is evidence of a field-level
    # removal; a partial before snapshot does not make the after snapshot's
    # absences unreliable.
    suppress_removed_fields = bool(new.incomplete or forced_incomplete)

    old_ids = set(old.items)
    new_ids = set(new.items)
    added = _RecordList(new.items[item_id] for item_id in sorted(new_ids - old_ids))
    removed_candidates = _RecordList(
        old.items[item_id] for item_id in sorted(old_ids - new_ids)
    )
    removed = _RecordList() if suppressed else removed_candidates
    suppressed_removed = removed_candidates if suppressed else _RecordList()

    modified = _RecordList()
    for item_id in sorted(old_ids & new_ids):
        before_item = old.items[item_id]
        after_item = new.items[item_id]
        if _canonical(before_item.attributes) == _canonical(after_item.attributes):
            continue
        changed_fields = _changed_fields(
            before_item,
            after_item,
            suppress_removed_fields=suppress_removed_fields,
        )
        if not changed_fields:
            continue
        modified.append(
            _AgendaItemChange(before_item, after_item, changed_fields)
        )

    reordered = _RecordList(_reorder_entries(old, new))

    return AgendaDiffResult(
        added=added,
        removed=removed,
        modified=modified,
        reordered=reordered,
        suppressed_removals=suppressed,
        incomplete_fetch=incomplete,
        before=old.metadata,
        after=new.metadata,
        suppressed_removed=suppressed_removed,
    )