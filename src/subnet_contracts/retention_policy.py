"""Deterministic grandfather/father/son retention planning for snapshots.

The public entry point is :func:`plan_snapshot_retention`.  It normalizes a
permissive snapshot input shape, merges duplicate ids, protects pinned and
referenced snapshots, selects one representative per UTC calendar bucket, and
returns the ids to keep and prune.

Input forms
-----------
``snapshots`` may be a single snapshot mapping, a mapping of ``id`` to snapshot
record, or an iterable of snapshot entries.  Strings, bytes and bytearrays are
not accepted as the outer iterable.  An entry may be a mapping or an object
with attributes.  The following field aliases are recognized (in priority
order where a single value is needed):

* id: ``id``, ``snapshot_id``, ``snapshot``, ``name``, ``key``, ``uid``;
* timestamp: ``timestamp_utc``, ``created_at_utc``, ``created_at``,
  ``timestamp``, ``time_utc``, ``time``, ``datetime``, ``date``, ``ts``,
  ``observed_at``, ``retrieved_at``;
* references: ``references``, ``referenced_ids``, ``referenced_snapshots``,
  ``reference_ids``, ``refs``, ``parents``, ``parent_ids``, ``parent_id``,
  ``base_snapshot_id``, ``base_id``, ``depends_on``, ``dependencies``;
* pinned flags: ``pinned``, ``is_pinned``, ``protected``, ``is_protected``,
  ``immutable``.

For a mapping of id to record, the mapping key is used as the id only when the
record has no usable id field.  Reference values may be a single id, an
iterable of ids, a mapping of ids to records (its keys are used), or snapshot
records/objects from which ids are extracted.

Timestamps may be :class:`datetime.datetime`, :class:`datetime.date`, an
``int``/``float`` Unix timestamp in seconds, or an ISO-8601 string (a trailing
``Z`` is accepted).  Naive datetimes are interpreted as UTC and all values are
normalized to UTC.  Missing or unparseable snapshot timestamps are retained
with reason ``"invalid_timestamp"``; an invalid ``now_utc`` raises instead.

Retention and protection
------------------------
Daily buckets are the ``keep_daily`` UTC dates ending today; weekly buckets are
the ``keep_weekly`` Monday-based ISO weeks ending with the current week;
monthly buckets are the ``keep_monthly`` ``(year, month)`` buckets ending with
the current month.  Only snapshots at or before ``now_utc`` participate in
bucket selection.  Each bucket contributes its latest snapshot, with ties
broken by the deterministic id sort key ``(type name, repr)``.  The three tiers
are unioned.

Snapshots after ``now_utc`` are always retained with reason ``"future"``.
Ids in ``pinned_ids``, entries with a truthy pinned flag, and ids referenced by
any input entry are never pruned.  Protection is computed from all input
entries, including entries that are themselves pruned or have invalid
timestamps, so transitive reference chains are covered naturally.  References
to ids absent from the input have no effect.

Duplicate ids are merged: references are unioned, pinned flags are ORed, and the
latest valid timestamp is used.  Inputs are never mutated.

Output
------
The returned dictionary has exactly ``keep``, ``prune`` and ``reasons`` keys.
``keep`` and ``prune`` are sorted by the same type-aware id key.  ``reasons``
contains every distinct input id exactly once; each reason list follows the
fixed order ``pinned``, ``referenced``, ``daily``, ``weekly``, ``monthly``,
``future``, ``invalid_timestamp``, ``outside_retention``.  Pruned ids have
exactly ``["outside_retention"]``; kept ids carry every applicable reason.

The implementation uses only the Python standard library, never reads the wall
clock, and is deterministic under input shuffling and repeated calls.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import date, datetime, time, timedelta, timezone
from typing import Any

__all__ = ["plan_snapshot_retention"]

_ID_ALIASES = ("id", "snapshot_id", "snapshot", "name", "key", "uid")
_TIMESTAMP_ALIASES = (
    "timestamp_utc",
    "created_at_utc",
    "created_at",
    "timestamp",
    "time_utc",
    "time",
    "datetime",
    "date",
    "ts",
    "observed_at",
    "retrieved_at",
)
_REFERENCE_ALIASES = (
    "references",
    "referenced_ids",
    "referenced_snapshots",
    "reference_ids",
    "refs",
    "parents",
    "parent_ids",
    "parent_id",
    "base_snapshot_id",
    "base_id",
    "depends_on",
    "dependencies",
)
_PINNED_ALIASES = ("pinned", "is_pinned", "protected", "is_protected", "immutable")
_ALL_FIELD_ALIASES = frozenset(
    _ID_ALIASES + _TIMESTAMP_ALIASES + _REFERENCE_ALIASES + _PINNED_ALIASES
)
_REASON_ORDER = (
    "pinned",
    "referenced",
    "daily",
    "weekly",
    "monthly",
    "future",
    "invalid_timestamp",
    "outside_retention",
)

_MISSING = object()
_UTC = timezone.utc


def _id_sort_key(value: Any) -> tuple[str, str]:
    """Return the specified deterministic, type-aware ordering key for an id."""

    return (type(value).__name__, repr(value))


def _get_field(entry: Any, alias: str) -> Any:
    if isinstance(entry, Mapping):
        if alias in entry:
            return entry[alias]
        return _MISSING
    try:
        return getattr(entry, alias)
    except AttributeError:
        return _MISSING
    except Exception:
        # A hostile or broken attribute provider should behave like a missing
        # optional field rather than making normalization non-deterministic.
        return _MISSING


def _first_id(entry: Any) -> Any:
    for alias in _ID_ALIASES:
        value = _get_field(entry, alias)
        if value is _MISSING or value is None:
            continue
        return value
    return _MISSING


def _is_record_like(value: Any) -> bool:
    """Whether *value* can plausibly be a snapshot record rather than a scalar."""

    if isinstance(value, Mapping):
        return True
    if isinstance(
        value,
        (
            str,
            bytes,
            bytearray,
            int,
            float,
            bool,
            datetime,
            date,
            time,
            timedelta,
        ),
    ):
        return False
    if isinstance(value, tuple) and hasattr(value, "_fields"):
        return True
    if any(
        _get_field(value, alias) is not _MISSING for alias in _ALL_FIELD_ALIASES
    ):
        return True
    if isinstance(value, (list, tuple, set, frozenset)):
        return False
    if hasattr(value, "__dict__"):
        return True
    return False


def _is_entry_object(value: Any) -> bool:
    """Whether *value* is a permissible mapping/object snapshot entry."""

    if isinstance(value, Mapping):
        return True
    if isinstance(
        value,
        (
            str,
            bytes,
            bytearray,
            int,
            float,
            bool,
            datetime,
            date,
            time,
            timedelta,
        ),
    ):
        return False
    if isinstance(value, tuple) and hasattr(value, "_fields"):
        return True
    if any(
        _get_field(value, alias) is not _MISSING for alias in _ALL_FIELD_ALIASES
    ):
        return True
    if isinstance(value, (list, tuple, set, frozenset)):
        return False
    if isinstance(value, Iterable) and not hasattr(value, "__dict__"):
        return False
    return True


def _mapping_is_id_mapping(value: Mapping) -> bool:
    """Distinguish a single snapshot mapping from an id -> record mapping."""

    if not value:
        return True
    if all(_is_record_like(item) for item in value.values()):
        return True
    return not any(alias in value for alias in _ALL_FIELD_ALIASES)


def _iter_snapshot_entries(snapshots: Any):
    if isinstance(snapshots, Mapping):
        if _mapping_is_id_mapping(snapshots):
            for snapshot_id, raw in snapshots.items():
                yield raw, snapshot_id
        else:
            yield snapshots, _MISSING
        return

    if isinstance(snapshots, (str, bytes, bytearray)):
        raise TypeError(
            "snapshots: must be a snapshot mapping, an id-to-snapshot mapping, "
            "or an iterable of snapshot entries"
        )

    try:
        iterator = iter(snapshots)
    except TypeError:
        raise TypeError(
            "snapshots: must be a snapshot mapping, an id-to-snapshot mapping, "
            "or an iterable of snapshot entries"
        ) from None
    for raw in iterator:
        yield raw, _MISSING


def _parse_timestamp(value: Any) -> datetime:
    """Parse a supported timestamp value and return an aware UTC datetime."""

    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, date):
        parsed = datetime(value.year, value.month, value.day, tzinfo=_UTC)
    elif isinstance(value, bool):
        raise TypeError("timestamp: bool is not a supported timestamp")
    elif isinstance(value, (int, float)):
        try:
            parsed = datetime.fromtimestamp(value, tz=_UTC)
        except (ValueError, OverflowError, OSError):
            raise ValueError("timestamp: Unix timestamp is out of range") from None
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            raise ValueError("timestamp: must not be empty")
        if text.endswith(("Z", "z")):
            text = text[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except (ValueError, TypeError, OverflowError):
            raise ValueError("timestamp: must be an ISO-8601 timestamp") from None
    else:
        raise TypeError("timestamp: unsupported timestamp type")

    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return parsed.replace(tzinfo=_UTC)
    try:
        return parsed.astimezone(_UTC)
    except (ValueError, OverflowError, OSError):
        raise ValueError("timestamp: cannot be normalized to UTC") from None


def _parse_now_utc(value: Any) -> datetime:
    try:
        return _parse_timestamp(value)
    except ValueError:
        raise ValueError("now_utc: invalid timestamp") from None
    except TypeError:
        raise TypeError(
            "now_utc: must be a supported timestamp value "
            "(datetime, date, Unix seconds, or ISO-8601 string)"
        ) from None


def _validate_count(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{label}: must be an integer")
    if value < 0:
        raise ValueError(f"{label}: must be >= 0")
    return value


def _normalize_pinned_ids(value: Any) -> set:
    if value is None:
        return set()
    if isinstance(value, (str, bytes, int)):
        values = (value,)
    elif isinstance(value, Mapping):
        values = value.keys()
    else:
        try:
            values = list(iter(value))
        except TypeError:
            raise TypeError(
                "pinned_ids: must be None, a single id, a mapping, or an iterable"
            ) from None
    try:
        return set(values)
    except TypeError:
        raise TypeError("pinned_ids: ids must be hashable") from None


def _normalize_reference_item(value: Any) -> set:
    if value is None:
        return set()
    if isinstance(value, Mapping):
        if _mapping_is_id_mapping(value):
            return set(value.keys())
        nested = _first_id(value)
        return set() if nested is _MISSING else {nested}
    if isinstance(value, (str, bytes)):
        return {value}
    if isinstance(value, bytearray):
        return set(value)
    if isinstance(value, (int, float, bool, datetime, date, time, timedelta)):
        return {value}
    if _is_record_like(value):
        nested = _first_id(value)
        if nested is not _MISSING:
            return {nested}
        try:
            hash(value)
        except TypeError:
            return set()
        return {value}
    return {value}


def _normalize_reference_value(value: Any) -> set:
    if value is None:
        return set()
    if isinstance(value, Mapping):
        if _mapping_is_id_mapping(value):
            return set(value.keys())
        nested = _first_id(value)
        return set() if nested is _MISSING else {nested}
    if isinstance(value, (str, bytes)):
        return {value}
    if isinstance(value, bytearray):
        return set(value)
    if isinstance(value, (int, float, bool, datetime, date, time, timedelta)):
        return {value}
    if _is_record_like(value):
        nested = _first_id(value)
        if nested is not _MISSING:
            return {nested}
        try:
            hash(value)
        except TypeError:
            return set()
        return {value}
    if isinstance(value, Iterable):
        references: set = set()
        for item in value:
            references.update(_normalize_reference_item(item))
        return references
    return {value}


def _extract_timestamp(entry: Any) -> datetime | None:
    for alias in _TIMESTAMP_ALIASES:
        value = _get_field(entry, alias)
        if value is _MISSING or value is None:
            continue
        try:
            return _parse_timestamp(value)
        except (TypeError, ValueError, OverflowError, OSError):
            return None
    return None


def _extract_pinned(entry: Any) -> bool:
    for alias in _PINNED_ALIASES:
        value = _get_field(entry, alias)
        if value is _MISSING or value is None:
            continue
        try:
            if bool(value):
                return True
        except Exception:
            continue
    return False


def _extract_references(entry: Any) -> set:
    references: set = set()
    for alias in _REFERENCE_ALIASES:
        value = _get_field(entry, alias)
        if value is _MISSING or value is None:
            continue
        references.update(_normalize_reference_value(value))
    return references


def _extract_record(raw: Any, injected_id: Any) -> tuple[Any, datetime | None, bool, set]:
    if not _is_entry_object(raw):
        raise TypeError(
            "snapshots: each entry must be a mapping or an object with attributes"
        )

    snapshot_id = _first_id(raw)
    if snapshot_id is _MISSING:
        if injected_id is _MISSING:
            raise ValueError("snapshots: entry is missing an id")
        snapshot_id = injected_id

    try:
        hash(snapshot_id)
    except TypeError:
        raise TypeError("snapshots: ids must be hashable") from None

    return (
        snapshot_id,
        _extract_timestamp(raw),
        _extract_pinned(raw),
        _extract_references(raw),
    )


def _normalize_snapshots(snapshots: Any) -> dict:
    records: dict = {}
    for raw, injected_id in _iter_snapshot_entries(snapshots):
        snapshot_id, timestamp, pinned, references = _extract_record(
            raw, injected_id
        )
        existing = records.get(snapshot_id)
        if existing is None:
            records[snapshot_id] = {
                "id": snapshot_id,
                "timestamp": timestamp,
                "pinned": pinned,
                "references": set(references),
            }
            continue

        if timestamp is not None and (
            existing["timestamp"] is None or timestamp > existing["timestamp"]
        ):
            existing["timestamp"] = timestamp
        existing["pinned"] = existing["pinned"] or pinned
        existing["references"].update(references)
    return records


def _daily_buckets(today: date, count: int) -> set:
    buckets: set = set()
    current = today
    for _ in range(count):
        buckets.add(current)
        try:
            current = current - timedelta(days=1)
        except OverflowError:
            break
    return buckets


def _weekly_buckets(today: date, count: int) -> set:
    buckets: set = set()
    current = today - timedelta(days=today.weekday())
    for _ in range(count):
        buckets.add(current)
        try:
            current = current - timedelta(weeks=1)
        except OverflowError:
            break
    return buckets


def _monthly_buckets(today: date, count: int) -> set:
    buckets: set = set()
    year, month = today.year, today.month
    for _ in range(count):
        buckets.add((year, month))
        if month == 1:
            if year == 1:
                break
            year, month = year - 1, 12
        else:
            month -= 1
    return buckets


def _offer_representative(representatives: dict, bucket: Any, record: dict) -> None:
    current = representatives.get(bucket)
    if current is None:
        representatives[bucket] = record
        return
    if record["timestamp"] > current["timestamp"]:
        representatives[bucket] = record
        return
    if record["timestamp"] == current["timestamp"] and _id_sort_key(
        record["id"]
    ) < _id_sort_key(current["id"]):
        representatives[bucket] = record


def _select_tier_reasons(
    records: dict,
    now: datetime,
    keep_daily: int,
    keep_weekly: int,
    keep_monthly: int,
) -> dict:
    tier_reasons = {snapshot_id: set() for snapshot_id in records}
    today = now.date()
    daily_buckets = _daily_buckets(today, keep_daily)
    weekly_buckets = _weekly_buckets(today, keep_weekly)
    monthly_buckets = _monthly_buckets(today, keep_monthly)

    daily_representatives: dict = {}
    weekly_representatives: dict = {}
    monthly_representatives: dict = {}

    for record in records.values():
        timestamp = record["timestamp"]
        if timestamp is None or timestamp > now:
            continue

        day = timestamp.date()
        if day in daily_buckets:
            _offer_representative(daily_representatives, day, record)

        week_start = day - timedelta(days=day.weekday())
        if week_start in weekly_buckets:
            _offer_representative(weekly_representatives, week_start, record)

        month = (timestamp.year, timestamp.month)
        if month in monthly_buckets:
            _offer_representative(monthly_representatives, month, record)

    for record in daily_representatives.values():
        tier_reasons[record["id"]].add("daily")
    for record in weekly_representatives.values():
        tier_reasons[record["id"]].add("weekly")
    for record in monthly_representatives.values():
        tier_reasons[record["id"]].add("monthly")
    return tier_reasons


def _build_reason_sets(
    records: dict,
    now: datetime,
    pinned_ids: set,
    tier_reasons: dict,
) -> dict:
    referenced_ids: set = set()
    for record in records.values():
        for referenced in record["references"]:
            if referenced in records:
                referenced_ids.add(referenced)

    reason_sets: dict = {}
    for snapshot_id, record in records.items():
        reasons = set(tier_reasons.get(snapshot_id, ()))
        if snapshot_id in pinned_ids or record["pinned"]:
            reasons.add("pinned")
        if snapshot_id in referenced_ids:
            reasons.add("referenced")

        timestamp = record["timestamp"]
        if timestamp is None:
            reasons.add("invalid_timestamp")
        elif timestamp > now:
            reasons.add("future")
        reason_sets[snapshot_id] = reasons
    return reason_sets


def plan_snapshot_retention(
    snapshots: Any,
    *,
    now_utc: Any,
    keep_daily: int = 14,
    keep_weekly: int = 8,
    keep_monthly: int = 12,
    pinned_ids: Any = (),
) -> dict:
    """Plan snapshot retention using UTC daily, weekly and monthly buckets.

    See the module docstring for accepted input forms, alias names, protection
    rules, bucket semantics and the exact output shape.  ``keep_daily``,
    ``keep_weekly`` and ``keep_monthly`` must be non-negative integers (bools
    are rejected).  ``pinned_ids`` may be ``None``, one bare string/bytes/int id, a
    mapping (its keys are used), or an iterable of ids.
    """

    now = _parse_now_utc(now_utc)
    keep_daily = _validate_count(keep_daily, "keep_daily")
    keep_weekly = _validate_count(keep_weekly, "keep_weekly")
    keep_monthly = _validate_count(keep_monthly, "keep_monthly")
    pinned = _normalize_pinned_ids(pinned_ids)

    records = _normalize_snapshots(snapshots)
    tier_reasons = _select_tier_reasons(
        records, now, keep_daily, keep_weekly, keep_monthly
    )
    reason_sets = _build_reason_sets(records, now, pinned, tier_reasons)

    keep: list = []
    prune: list = []
    reasons: dict = {}
    for snapshot_id in sorted(records, key=_id_sort_key):
        applicable = reason_sets[snapshot_id]
        if applicable:
            keep.append(snapshot_id)
            reasons[snapshot_id] = [
                reason for reason in _REASON_ORDER if reason in applicable
            ]
        else:
            prune.append(snapshot_id)
            reasons[snapshot_id] = ["outside_retention"]

    return {"keep": keep, "prune": prune, "reasons": reasons}