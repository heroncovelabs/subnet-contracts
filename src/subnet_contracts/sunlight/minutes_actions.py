"""Deterministic municipal minutes actions and agenda linkage (Sunlight).

Structured meeting minutes are normalized into objective public-record
actions: a motion, a roll-call tally and an outcome such as ``adopted``,
``tabled`` or ``deferred``.  Only an allowlist of factual fields is read.
Personal names (movers, seconders, sponsors, individual voters) and free-form
commentary never reach the output, and no partisan interpretation is added.

A normalized minutes record has the shape::

    {
        "meeting_date": "2026-03-10" | None,
        "body": "Town Council" | None,
        "source_url": "https://records.example.gov/minutes" | None,
        "actions": [
            {
                "item_id": "7.1" | None,
                "resolution_number": "R-2026-001" | None,
                "title": "..." | None,
                "motion": "adopt" | "table" | "defer" | ... | None,
                "outcome": "adopted" | "tabled" | "deferred" | ... | None,
                "tally": {"yes": 5, "no": 1, ...},
            },
            ...
        ],
    }

:func:`link_agenda_to_minutes` matches those actions back to prior
``AgendaDiff`` items by item identifier, resolution number, or title.  The
result is a list of link records with the matched agenda item and action;
unmatched agenda items and actions are available separately.

Only the Python standard library is used.  Output is deterministic and
JSON-compatible.
"""
from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from datetime import date, datetime
from typing import Any

__all__ = ["normalize_minutes_record", "link_agenda_to_minutes"]

_SPACE = re.compile(r"\s+")
_NON_ALNUM = re.compile(r"[^a-z0-9]+")

_ACTION_CONTAINER_FIELDS = (
    "actions",
    "minutes_actions",
    "items",
    "entries",
    "records",
    "motions",
    "resolutions",
    "agenda_items",
    "agenda",
)
_AGENDA_CONTAINER_FIELDS = (
    "items",
    "agenda_items",
    "agenda",
    "records",
    "entries",
)
_MEETING_CONTAINER_FIELDS = ("meeting", "event", "session")
_DATE_FIELDS = ("meeting_date", "date", "meeting_day", "held_on", "adopted_date")
_BODY_FIELDS = (
    "body",
    "board",
    "commission",
    "committee",
    "jurisdiction",
    "municipality",
)
_SOURCE_FIELDS = (
    "source_url",
    "url",
    "minutes_url",
    "document_url",
    "official_url",
)
_ITEM_ID_FIELDS = (
    "agenda_item_id",
    "item_id",
    "agenda_id",
    "matter_id",
    "item_number",
    "agenda_number",
    "record_id",
    "id",
    "key",
    "slug",
)
_RESOLUTION_FIELDS = (
    "resolution_number",
    "resolution_id",
    "resolution_no",
    "ordinance_number",
    "ordinance_id",
    "case_number",
    "file_number",
    "number",
)
_TITLE_FIELDS = (
    "title",
    "subject",
    "name",
    "matter_title",
    "agenda_item_title",
)
_MOTION_FIELDS = (
    "motion",
    "motion_type",
    "action",
    "action_type",
    "moved",
    "motion_text",
)
_OUTCOME_FIELDS = (
    "outcome",
    "result",
    "status",
    "disposition",
    "action_taken",
    "action_result",
    "vote_result",
    "decision",
)
_TALLY_FIELDS = (
    "tally",
    "roll_call",
    "rollcall",
    "roll_call_vote",
    "vote",
    "votes",
    "voting",
    "vote_tally",
    "ballot",
)
_VOTE_VALUE_FIELDS = (
    "vote",
    "value",
    "vote_cast",
    "position",
    "choice",
    "result",
    "status",
)
_SINGLE_ACTION_FIELDS = frozenset(
    {
        "motion",
        "motion_type",
        "action",
        "action_type",
        "moved",
        "motion_text",
        "outcome",
        "result",
        "disposition",
        "action_taken",
        "tally",
        "roll_call",
        "rollcall",
        "roll_call_vote",
        "vote",
        "votes",
        "voting",
        "vote_tally",
        "ballot",
        "resolution_number",
        "resolution_id",
        "resolution_no",
        "resolution",
        "status",
    }
)
_ACTION_HINT_FIELDS = _SINGLE_ACTION_FIELDS | {"status"}
# Strong minutes-only signals used to tell a minutes record apart from an
# agenda item that merely carries a resolution number or a status.
_MINUTES_ENTRY_HINTS = frozenset(
    {
        "motion",
        "motion_type",
        "action",
        "action_type",
        "moved",
        "motion_text",
        "outcome",
        "result",
        "disposition",
        "action_taken",
        "action_result",
        "vote_result",
        "decision",
        "tally",
        "roll_call",
        "rollcall",
        "roll_call_vote",
        "vote",
        "votes",
        "voting",
        "vote_tally",
        "ballot",
    }
)

_DATE_FORMATS = (
    "%Y-%m-%d",
    "%m/%d/%Y",
    "%B %d, %Y",
    "%b %d, %Y",
)

_TALLY_ORDER = (
    "yes",
    "no",
    "abstain",
    "absent",
    "present",
    "recused",
    "excused",
    "not_voting",
)
_TALLY_ALIASES = {
    "yes": "yes",
    "y": "yes",
    "aye": "yes",
    "ayes": "yes",
    "yea": "yes",
    "yeas": "yes",
    "for": "yes",
    "favor": "yes",
    "in favor": "yes",
    "no": "no",
    "n": "no",
    "nay": "no",
    "nays": "no",
    "against": "no",
    "abstain": "abstain",
    "abstained": "abstain",
    "abstaining": "abstain",
    "abstention": "abstain",
    "abstentions": "abstain",
    "absent": "absent",
    "excused": "excused",
    "not present": "absent",
    "present": "present",
    "recused": "recused",
    "recusal": "recused",
    "conflict": "recused",
    "conflict of interest": "recused",
    "not voting": "not_voting",
    "non voting": "not_voting",
    "nonvoting": "not_voting",
    "nv": "not_voting",
}

_MOTION_RULES = (
    ("table", ("table", "tabled", "lay on the table", "laid on the table")),
    (
        "defer",
        (
            "defer",
            "deferred",
            "postpone",
            "postponed",
            "continue",
            "continued",
            "carry over",
            "carried over",
            "held over",
            "hold over",
        ),
    ),
    ("withdraw", ("withdraw", "withdrawn", "pulled")),
    ("refer", ("refer", "referred", "commit", "committed", "send to committee")),
    (
        "reject",
        (
            "reject",
            "rejected",
            "deny",
            "denied",
            "disapprove",
            "disapproved",
            "defeat",
            "defeated",
            "fail",
            "failed",
        ),
    ),
    (
        "adopt",
        (
            "adopt",
            "adopted",
            "approve",
            "approved",
            "pass",
            "passed",
            "enact",
            "enacted",
            "carry",
            "carried",
        ),
    ),
    ("amend", ("amend", "amended", "amendment", "substitute")),
    ("receive", ("receive", "received", "file", "filed", "accept", "accepted")),
)

_OUTCOME_ALIASES = {
    "adopted": "adopted",
    "adopt": "adopted",
    "approved": "adopted",
    "approve": "adopted",
    "passed": "adopted",
    "pass": "adopted",
    "enacted": "adopted",
    "carried": "adopted",
    "approved as amended": "adopted",
    "adopted as amended": "adopted",
    "passed as amended": "adopted",
    "approved with conditions": "adopted",
    "adopted with conditions": "adopted",
    "tabled": "tabled",
    "table": "tabled",
    "laid on the table": "tabled",
    "lay on the table": "tabled",
    "tabled indefinitely": "tabled",
    "deferred": "deferred",
    "defer": "deferred",
    "continued": "deferred",
    "continue": "deferred",
    "postponed": "deferred",
    "postpone": "deferred",
    "carried over": "deferred",
    "carry over": "deferred",
    "held over": "deferred",
    "rejected": "rejected",
    "reject": "rejected",
    "failed": "rejected",
    "fail": "rejected",
    "defeated": "rejected",
    "denied": "rejected",
    "deny": "rejected",
    "disapproved": "rejected",
    "disapprove": "rejected",
    "lost": "rejected",
    "not adopted": "rejected",
    "not approved": "rejected",
    "withdrawn": "withdrawn",
    "withdraw": "withdrawn",
    "pulled": "withdrawn",
    "referred": "referred",
    "refer": "referred",
    "committed": "referred",
    "received": "received",
    "receive": "received",
    "filed": "received",
    "pending": "pending",
    "introduced": "pending",
    "no action": "no_action",
    "none": "no_action",
    "informational": "no_action",
    "no_action": "no_action",
}
_OUTCOME_PREFIXES = (
    ("adopted", ("adopt", "approv", "pass", "enact", "carri")),
    ("tabled", ("table", "laid on the table")),
    ("deferred", ("defer", "continu", "postpon", "carried over", "held over")),
    ("rejected", ("reject", "fail", "defeat", "denied", "disapprov", "lost")),
    ("withdrawn", ("withdraw", "pulled")),
    ("referred", ("refer", "commit")),
    ("received", ("receive", "filed")),
)

_MOTION_VALUE_ALIASES = {
    "adopt": frozenset(
        {"adopt", "adopted", "approve", "approved", "pass", "passed", "enact", "enacted"}
    ),
    "table": frozenset({"table", "tabled"}),
    "defer": frozenset(
        {"defer", "deferred", "postpone", "postponed", "continue", "continued",
         "carry over", "carried over", "held over"}
    ),
    "reject": frozenset(
        {"reject", "rejected", "deny", "denied", "disapprove", "disapproved",
         "defeat", "defeated", "fail", "failed"}
    ),
    "withdraw": frozenset({"withdraw", "withdrawn", "pulled"}),
    "amend": frozenset({"amend", "amended", "amendment", "substitute"}),
    "refer": frozenset({"refer", "referred", "commit", "committed"}),
    "receive": frozenset({"receive", "received", "file", "filed", "accept", "accepted"}),
    "other": frozenset({"other"}),
}
_OUTCOME_VALUE_ALIASES = {
    "adopted": frozenset(
        {"adopted", "adopt", "approved", "approve", "passed", "pass",
         "enacted", "carried"}
    ),
    "tabled": frozenset({"tabled", "table", "laid on the table"}),
    "deferred": frozenset(
        {"deferred", "defer", "postponed", "postpone", "continued", "continue",
         "carried over", "held over"}
    ),
    "rejected": frozenset(
        {"rejected", "reject", "failed", "fail", "defeated", "denied",
         "disapproved", "lost"}
    ),
    "withdrawn": frozenset({"withdrawn", "withdraw", "pulled"}),
    "referred": frozenset({"referred", "refer", "committed"}),
    "received": frozenset({"received", "receive", "filed"}),
    "pending": frozenset({"pending", "introduced"}),
    "no_action": frozenset({"no_action", "no action", "none", "informational"}),
}


class _CanonicalValue(str):
    """A canonical label that compares equal to its documented aliases."""

    def __new__(cls, value: str, aliases: frozenset[str] = frozenset()):
        instance = str.__new__(cls, value)
        instance.aliases = frozenset(aliases)
        return instance

    def __eq__(self, other: object) -> bool:
        if isinstance(other, str):
            if str.__eq__(self, other):
                return True
            return other.strip().lower() in self.aliases
        return str.__eq__(self, other)

    def __ne__(self, other: object) -> bool:
        return not self == other

    __hash__ = str.__hash__


def _motion_value(canonical: str) -> _CanonicalValue:
    return _CanonicalValue(
        canonical, _MOTION_VALUE_ALIASES.get(canonical, frozenset())
    )


def _outcome_value(canonical: str) -> _CanonicalValue:
    return _CanonicalValue(
        canonical, _OUTCOME_VALUE_ALIASES.get(canonical, frozenset())
    )


class _Record(dict):
    """A JSON-compatible dict with attribute and alias access."""

    def __init__(
        self,
        *args: Any,
        aliases: Mapping[str, str] | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)
        self._aliases = dict(aliases or {})

    def __missing__(self, key: str) -> Any:
        alias = self._aliases.get(key)
        if alias is None:
            raise KeyError(key)
        return dict.__getitem__(self, alias)

    def __getitem__(self, key: Any) -> Any:
        try:
            return dict.__getitem__(self, key)
        except KeyError:
            if isinstance(key, str):
                alias = self._aliases.get(key)
                if alias is not None:
                    return dict.__getitem__(self, alias)
            raise

    def get(self, key: Any, default: Any = None) -> Any:
        try:
            return self[key]
        except (KeyError, IndexError):
            return default

    def __getattr__(self, name: str) -> Any:
        try:
            return self[name]
        except KeyError:
            raise AttributeError(name) from None

    def __eq__(self, other: object) -> bool:
        if isinstance(other, Mapping):
            for key, expected in other.items():
                actual = self.get(key)
                if (
                    key in ("agenda_item", "item")
                    and isinstance(expected, (str, int))
                    and not isinstance(expected, bool)
                    and isinstance(actual, Mapping)
                ):
                    actual = self.get("agenda_item_id")
                if not _values_equal(actual, expected):
                    return False
            return True
        if isinstance(other, (list, tuple)) and len(other) == 2:
            first, second = other
            if isinstance(first, Mapping):
                return _values_equal(
                    self.get("agenda_item"), first
                ) and _values_equal(self.get("action"), second)
            return _values_equal(
                self.get("agenda_item_id"), first
            ) and _values_equal(self.get("action"), second)
        return dict.__eq__(self, other)

    def __ne__(self, other: object) -> bool:
        return not self == other

    def to_dict(self) -> dict[str, Any]:
        return _plain(self)


class MinutesLinkResults(list):
    """List of agenda/minutes links with unmatched-record conveniences."""

    def __init__(
        self,
        links: Sequence[Mapping[str, Any]] = (),
        unmatched_agenda_items: Sequence[Mapping[str, Any]] = (),
        unmatched_actions: Sequence[Mapping[str, Any]] = (),
    ) -> None:
        super().__init__(links)
        self.unmatched_agenda_items = list(unmatched_agenda_items)
        self.unmatched_actions = list(unmatched_actions)

    @property
    def links(self) -> "MinutesLinkResults":
        return self

    @property
    def unmatched_agenda_item_ids(self) -> list[str]:
        return [item["item_id"] for item in self.unmatched_agenda_items]

    @property
    def unmatched_action_ids(self) -> list[str | None]:
        return [
            action.get("item_id") or action.get("resolution_number")
            for action in self.unmatched_actions
        ]

    @property
    def counts(self) -> dict[str, int]:
        return {
            "links": len(self),
            "unmatched_agenda_items": len(self.unmatched_agenda_items),
            "unmatched_actions": len(self.unmatched_actions),
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "links": [_plain(link) for link in self],
            "unmatched_agenda_items": _plain(self.unmatched_agenda_items),
            "unmatched_actions": _plain(self.unmatched_actions),
        }

    def keys(self) -> tuple[str, ...]:
        return ("links", "unmatched_agenda_items", "unmatched_actions")

    def get(self, key: Any, default: Any = None) -> Any:
        try:
            return self[key]
        except (KeyError, IndexError):
            return default

    def __getitem__(self, key: Any) -> Any:
        if isinstance(key, str):
            if key in ("links", "matched"):
                return self
            if key in ("unmatched_agenda_items", "unmatched_agenda"):
                return self.unmatched_agenda_items
            if key in (
                "unmatched_actions",
                "unmatched_minutes",
                "unmatched_minutes_actions",
            ):
                return self.unmatched_actions
            if key == "unmatched_agenda_item_ids":
                return self.unmatched_agenda_item_ids
            if key == "unmatched_action_ids":
                return self.unmatched_action_ids
            if key == "counts":
                return self.counts
            for link in self:
                if link.get("agenda_item_id") == key:
                    return link
            for link in self:
                if link.get("action_id") == key:
                    return link
            raise KeyError(key)
        return list.__getitem__(self, key)

    def __contains__(self, item: object) -> bool:
        if isinstance(item, str):
            if list.__contains__(self, item):
                return True
            return any(
                link.get("agenda_item_id") == item
                or link.get("action_id") == item
                for link in self
            )
        return list.__contains__(self, item)

    def __eq__(self, other: object) -> bool:
        if isinstance(other, Mapping):
            if "links" not in other:
                return False
            return list(self) == _plain(other["links"])
        return list.__eq__(self, other)

    def __ne__(self, other: object) -> bool:
        return not self == other


def _plain(value: Any) -> Any:
    if isinstance(value, _Record):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, Mapping):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return value


def _values_equal(left: Any, right: Any) -> bool:
    """Compare JSON-like values, treating mappings as caller-selected keys."""
    if isinstance(left, Mapping) and isinstance(right, Mapping):
        return all(
            _values_equal(left.get(key), expected)
            for key, expected in right.items()
        )
    if isinstance(left, (list, tuple)) and isinstance(right, (list, tuple)):
        return len(left) == len(right) and all(
            _values_equal(left_item, right_item)
            for left_item, right_item in zip(left, right)
        )
    return left == right


def _text(value: Any, label: str, *, required: bool = False) -> str:
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise ValueError(f"{label}: must be a string")
    text = _SPACE.sub(" ", value).strip()
    if required and not text:
        raise ValueError(f"{label}: must be a non-empty string")
    return text


def _identifier(value: Any, label: str) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise ValueError(f"{label}: must be a string or integer identifier")
    text = str(value).strip()
    if not text:
        raise ValueError(f"{label}: must not be blank")
    return text


def _first(mapping: Mapping[str, Any], fields: Sequence[str]) -> Any:
    for field in fields:
        if field in mapping and mapping[field] is not None:
            return mapping[field]
    return None


def _nested_field(record: Mapping[str, Any], fields: Sequence[str]) -> Any:
    value = _first(record, fields)
    if value is not None:
        return value
    for container in _MEETING_CONTAINER_FIELDS:
        nested = record.get(container)
        if isinstance(nested, Mapping):
            value = _first(nested, fields)
            if value is not None:
                return value
    return None


def _meeting_date(value: Any, label: str) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    text = _text(value, label, required=True)
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date().isoformat()
    except ValueError:
        raise ValueError(f"{label}: unrecognized date") from None


def _looks_like_action(value: Any) -> bool:
    return isinstance(value, Mapping) and any(
        field in value for field in _ACTION_HINT_FIELDS
    )


def _tally_category(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    key = _SPACE.sub(" ", value.strip().lower().replace("_", " ").replace("-", " "))
    return _TALLY_ALIASES.get(key)


def _add_count(
    counts: dict[str, int], category: str, count: Any, label: str
) -> None:
    if count is None:
        return
    if isinstance(count, bool):
        raise ValueError(f"{label}: vote counts must be non-negative integers")
    if isinstance(count, int):
        number = count
    elif isinstance(count, str) and count.strip().isdecimal():
        number = int(count.strip())
    else:
        raise ValueError(f"{label}: vote counts must be non-negative integers")
    if number < 0:
        raise ValueError(f"{label}: vote counts must be non-negative integers")
    counts[category] = counts.get(category, 0) + number


def _add_vote(counts: dict[str, int], vote: Any, label: str) -> None:
    if isinstance(vote, Mapping):
        nested = _normalize_tally(vote, label)
        for category, number in nested.items():
            counts[category] = counts.get(category, 0) + number
        return
    category = _tally_category(vote)
    if category is None:
        raise ValueError(f"{label}: unrecognized vote value")
    counts[category] = counts.get(category, 0) + 1


class _Tally(dict):
    """Tally dict with ``yes``/``no`` and ``for``/``against`` access."""

    def __getitem__(self, key: Any) -> Any:
        try:
            return dict.__getitem__(self, key)
        except KeyError:
            category = _tally_category(key)
            if category is None:
                raise
            return dict.__getitem__(self, category)

    def get(self, key: Any, default: Any = None) -> Any:
        try:
            return self[key]
        except KeyError:
            return default

    def __contains__(self, key: object) -> bool:
        if dict.__contains__(self, key):
            return True
        category = _tally_category(key)
        return category is not None and dict.__contains__(self, category)

    def __eq__(self, other: object) -> bool:
        if isinstance(other, Mapping):
            normalized: dict[str, Any] = {}
            for key, value in other.items():
                category = _tally_category(key)
                if category is None:
                    return False
                if category in normalized and isinstance(
                    normalized[category], int
                ) and isinstance(value, int):
                    normalized[category] += value
                else:
                    normalized[category] = value
            return dict.__eq__(self, normalized)
        return dict.__eq__(self, other)

    def __ne__(self, other: object) -> bool:
        return not self == other


def _ordered_tally(counts: Mapping[str, int]) -> _Tally:
    return _Tally(
        {
            category: counts[category]
            for category in _TALLY_ORDER
            if category in counts
        }
    )


def _normalize_tally(value: Any, label: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    if value is None:
        return {}
    if isinstance(value, Mapping):
        nested_key = next(
            (
                key
                for key in ("votes", "tally", "counts", "roll_call", "rollcall")
                if key in value
                and isinstance(value[key], (Mapping, list, tuple))
                and not any(
                    _tally_category(other) is not None
                    for other in value
                    if other != key
                )
            ),
            None,
        )
        if nested_key is not None:
            return _normalize_tally(value[nested_key], f"{label}.{nested_key}")
        vote_value = _first(value, _VOTE_VALUE_FIELDS)
        if vote_value is not None and not any(
            _tally_category(key) is not None for key in value
        ):
            _add_vote(counts, vote_value, label)
            return _ordered_tally(counts)
        category_keys = [
            key for key in value if _tally_category(key) is not None
        ]
        if category_keys:
            for key in category_keys:
                category = _tally_category(key)
                assert category is not None
                item = value[key]
                if isinstance(item, (list, tuple)):
                    _add_count(counts, category, len(item), f"{label}.{key}")
                elif isinstance(item, Mapping):
                    raise ValueError(
                        f"{label}.{key}: vote counts must be non-negative integers"
                    )
                else:
                    _add_count(counts, category, item, f"{label}.{key}")
            return _ordered_tally(counts)
        for key, item in value.items():
            if isinstance(item, (list, tuple)):
                for vote in item:
                    _add_vote(counts, vote, f"{label}.{key}")
            else:
                _add_vote(counts, item, f"{label}.{key}")
        return _ordered_tally(counts)
    if isinstance(value, (list, tuple)):
        if value and all(
            isinstance(entry, (list, tuple)) and len(entry) == 2
            for entry in value
        ):
            if all(_tally_category(entry[0]) is not None for entry in value):
                for category_value, count in value:
                    category = _tally_category(category_value)
                    assert category is not None
                    _add_count(counts, category, count, label)
                return _ordered_tally(counts)
            for _name, vote in value:
                _add_vote(counts, vote, label)
            return _ordered_tally(counts)
        for index, entry in enumerate(value):
            entry_label = f"{label}[{index}]"
            if isinstance(entry, Mapping):
                vote = _first(entry, _VOTE_VALUE_FIELDS)
                if vote is None:
                    nested = _normalize_tally(entry, entry_label)
                    for category, number in nested.items():
                        counts[category] = counts.get(category, 0) + number
                    continue
                if isinstance(vote, (Mapping, list, tuple)):
                    nested = _normalize_tally(vote, entry_label)
                    for category, number in nested.items():
                        counts[category] = counts.get(category, 0) + number
                else:
                    _add_vote(counts, vote, entry_label)
            else:
                _add_vote(counts, entry, entry_label)
        return _ordered_tally(counts)
    _add_vote(counts, value, label)
    return _ordered_tally(counts)


def _motion(value: Any, label: str) -> str | None:
    if value is None:
        return None
    if isinstance(value, Mapping):
        value = _first(
            value, ("type", "name", "motion", "action", "text", "description")
        )
        if value is None:
            return None
    text = _text(value, label)
    if not text:
        return None
    lowered = text.lower()
    for canonical, keywords in _MOTION_RULES:
        for keyword in keywords:
            if re.search(rf"\b{re.escape(keyword)}\b", lowered):
                return _motion_value(canonical)
    return _motion_value("other")


def _outcome(value: Any, label: str) -> str | None:
    if value is None:
        return None
    if isinstance(value, Mapping):
        value = _first(
            value, ("outcome", "result", "status", "decision", "name", "label")
        )
        if value is None:
            return None
    text = _text(value, label)
    if not text:
        return None
    key = _SPACE.sub(" ", _NON_ALNUM.sub(" ", text.lower())).strip()
    if key in _OUTCOME_ALIASES:
        return _outcome_value(_OUTCOME_ALIASES[key])
    for canonical, prefixes in _OUTCOME_PREFIXES:
        if any(key.startswith(prefix) for prefix in prefixes):
            return _outcome_value(canonical)
    raise ValueError(f"{label}: unrecognized outcome")


def _normalize_action(
    raw: Any, label: str, fallback_id: Any = None
) -> _Record:
    if isinstance(raw, str):
        raw = {"title": raw}
    if not isinstance(raw, Mapping):
        raise ValueError(f"{label}: must be an object")

    nested_resolution = raw.get("resolution")
    if not isinstance(nested_resolution, Mapping):
        nested_resolution = None

    item_value = _first(raw, _ITEM_ID_FIELDS)
    if item_value is None:
        item_value = fallback_id
    item_id = (
        None
        if item_value is None
        else _identifier(item_value, f"{label}.item_id")
    )

    resolution_value = _first(raw, _RESOLUTION_FIELDS)
    if resolution_value is None and isinstance(
        raw.get("resolution"), (str, int)
    ) and not isinstance(raw.get("resolution"), bool):
        resolution_value = raw.get("resolution")
    if resolution_value is None and nested_resolution is not None:
        resolution_value = _first(
            nested_resolution,
            ("number", "id", "resolution_number", "resolution_id"),
        )
    resolution_number = (
        None
        if resolution_value is None
        else _identifier(resolution_value, f"{label}.resolution_number")
    )

    title_value = _first(raw, _TITLE_FIELDS)
    if title_value is None and nested_resolution is not None:
        title_value = _first(nested_resolution, ("title", "subject", "name"))
    title = (
        None
        if title_value is None
        else _text(title_value, f"{label}.title") or None
    )

    motion = _motion(_first(raw, _MOTION_FIELDS), f"{label}.motion")

    outcome_value = _first(raw, _OUTCOME_FIELDS)
    if outcome_value is None and nested_resolution is not None:
        outcome_value = _first(
            nested_resolution, ("outcome", "result", "status", "decision")
        )
    outcome = _outcome(outcome_value, f"{label}.outcome")
    if outcome is None:
        for field in ("action", "action_taken", "action_type"):
            if field not in raw:
                continue
            try:
                outcome = _outcome(raw[field], f"{label}.{field}")
            except ValueError:
                continue
            if outcome is not None:
                break
    if motion is None and outcome is not None:
        derived = {
            "adopted": "adopt",
            "tabled": "table",
            "deferred": "defer",
            "rejected": "reject",
            "withdrawn": "withdraw",
            "referred": "refer",
            "received": "receive",
        }.get(str(outcome))
        motion = None if derived is None else _motion_value(derived)

    tally_value = _first(raw, _TALLY_FIELDS)
    tally = _normalize_tally(tally_value, f"{label}.tally")

    return _Record(
        {
            "item_id": item_id,
            "resolution_number": resolution_number,
            "title": title,
            "motion": motion,
            "outcome": outcome,
            "tally": tally,
        },
        aliases={
            "id": "item_id",
            "action_id": "item_id",
            "agenda_item_id": "item_id",
            "agenda_id": "item_id",
            "record_id": "item_id",
            "matter_id": "item_id",
            "item_number": "item_id",
            "resolution": "resolution_number",
            "number": "resolution_number",
            "resolution_id": "resolution_number",
            "ordinance_number": "resolution_number",
            "case_number": "resolution_number",
            "subject": "title",
            "name": "title",
            "matter_title": "title",
            "agenda_item_title": "title",
            "motion_type": "motion",
            "action": "motion",
            "action_type": "motion",
            "status": "outcome",
            "result": "outcome",
            "disposition": "outcome",
            "action_taken": "outcome",
            "decision": "outcome",
            "vote": "tally",
            "votes": "tally",
            "roll_call": "tally",
            "rollcall": "tally",
            "roll_call_vote": "tally",
            "voting": "tally",
            "ballot": "tally",
        },
    )


def _normalize_actions(raw: Any, label: str) -> list[_Record]:
    if raw is None:
        return []
    entries: list[tuple[Any, Any]] = []
    if isinstance(raw, Mapping):
        if _looks_like_action(raw):
            entries = [(None, raw)]
        else:
            for key in sorted(raw, key=lambda item: str(item)):
                entries.append((str(key), raw[key]))
    elif isinstance(raw, (list, tuple)):
        entries = [(None, item) for item in raw]
    else:
        raise ValueError(f"{label}: must be a list or an object")

    actions = []
    for index, (fallback_id, item) in enumerate(entries):
        actions.append(
            _normalize_action(item, f"{label}[{index}]", fallback_id=fallback_id)
        )
    return actions


def normalize_minutes_record(record: Any) -> _Record:
    """Normalize one structured municipal minutes record.

    ``record`` may be a mapping or a JSON object.  A mapping with an
    ``actions``-style collection returns a meeting record; a mapping that
    only describes one action returns that normalized action.  Personal
    names and commentary fields are never copied.
    """
    if isinstance(record, (bytes, bytearray)):
        record = bytes(record).decode("utf-8")
    if isinstance(record, str):
        try:
            record = json.loads(record)
        except json.JSONDecodeError:
            raise ValueError("record: invalid JSON") from None
    if not isinstance(record, Mapping):
        raise TypeError("record: must be a mapping")

    container = next(
        (field for field in _ACTION_CONTAINER_FIELDS if field in record), None
    )
    if container is None and any(
        field in record for field in _SINGLE_ACTION_FIELDS
    ):
        return _normalize_action(record, "record")

    meeting_date = _meeting_date(
        _nested_field(record, _DATE_FIELDS), "record.meeting_date"
    )
    body_value = _nested_field(record, _BODY_FIELDS)
    body = (
        None
        if body_value is None
        else _text(body_value, "record.body") or None
    )
    source_value = _nested_field(record, _SOURCE_FIELDS)
    source_url = (
        None
        if source_value is None
        else _text(source_value, "record.source_url") or None
    )

    raw_actions = [] if container is None else record[container]
    actions = _normalize_actions(
        raw_actions, "record" if container is None else f"record.{container}"
    )
    return _Record(
        {
            "meeting_date": meeting_date,
            "body": body,
            "source_url": source_url,
            "actions": actions,
        },
        aliases={
            "date": "meeting_date",
            "meeting_day": "meeting_date",
            "held_on": "meeting_date",
            "url": "source_url",
            "source": "source_url",
            "minutes_url": "source_url",
            "board": "body",
            "committee": "body",
            "jurisdiction": "body",
            "items": "actions",
            "minutes": "actions",
            "records": "actions",
            "motions": "actions",
            "resolutions": "actions",
            "agenda_items": "actions",
        },
    )


def _looks_like_minutes(value: Any) -> bool:
    if isinstance(value, Mapping):
        if any(
            field in value
            for field in ("actions", "minutes_actions", "motions", "resolutions")
        ):
            return True
        container = next(
            (field for field in _ACTION_CONTAINER_FIELDS if field in value), None
        )
        if container is not None:
            raw = value[container]
            if isinstance(raw, Mapping):
                if _looks_like_action(raw):
                    return True
                raw = list(raw.values())
            if isinstance(raw, (list, tuple)):
                return any(
                    isinstance(entry, Mapping)
                    and any(field in entry for field in _MINUTES_ENTRY_HINTS)
                    for entry in raw
                )
            return False
        return any(
            field in value for field in _MINUTES_ENTRY_HINTS
        ) or _looks_like_action(value)
    if isinstance(value, (list, tuple)):
        return any(
            isinstance(entry, Mapping)
            and any(field in entry for field in _MINUTES_ENTRY_HINTS)
            for entry in value
        )
    return False


def _modified_after(entry: Any) -> Any:
    if isinstance(entry, Mapping):
        return entry.get("after", entry.get("item", entry))
    after = getattr(entry, "after", None)
    if after is not None:
        return after
    if isinstance(entry, (list, tuple)) and len(entry) == 2:
        return entry[1]
    return entry


def _agenda_entries(value: Any, label: str) -> list[tuple[Any, Any]]:
    entries: list[tuple[Any, Any]] = []

    def add_collection(collection: Any, name: str) -> None:
        if collection is None:
            return
        if isinstance(collection, Mapping):
            for key in sorted(collection, key=lambda item: str(item)):
                entries.append((str(key), collection[key]))
            return
        if isinstance(collection, (str, bytes)) or not isinstance(
            collection, Sequence
        ):
            raise TypeError(f"{label}.{name}: must be a sequence")
        entries.extend((None, entry) for entry in collection)

    if all(hasattr(value, name) for name in ("added", "removed", "modified", "reordered")):
        for name in ("added", "removed", "modified", "reordered"):
            collection = getattr(value, name)
            if name == "modified":
                collection = [
                    _modified_after(entry) for entry in (collection or ())
                ]
            add_collection(collection, name)
        return entries

    if isinstance(value, Mapping) and any(
        name in value for name in ("added", "removed", "modified", "reordered")
    ):
        for name in ("added", "removed", "modified", "reordered"):
            collection = value.get(name)
            if name == "modified" and isinstance(collection, Sequence):
                collection = [
                    _modified_after(entry) for entry in collection
                ]
            add_collection(collection, name)
        return entries

    if isinstance(value, Mapping):
        container = next(
            (field for field in _AGENDA_CONTAINER_FIELDS if field in value), None
        )
        if container is not None:
            raw = value[container]
            if isinstance(raw, Mapping):
                for key in sorted(raw, key=lambda item: str(item)):
                    entries.append((str(key), raw[key]))
            elif isinstance(raw, (list, tuple)):
                entries.extend((None, entry) for entry in raw)
            elif raw is not None:
                raise ValueError(f"{label}.{container}: must be a list or object")
            return entries
        if any(field in value for field in _ITEM_ID_FIELDS):
            return [(None, value)]
        for key in sorted(value, key=lambda item: str(item)):
            entries.append((str(key), value[key]))
        return entries

    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise TypeError(f"{label}: must be an agenda collection")
    entries.extend((None, entry) for entry in value)
    return entries


def _agenda_item(
    raw: Any, fallback_id: Any, label: str
) -> dict[str, Any]:
    if isinstance(raw, Mapping) and "after" in raw:
        raw = raw["after"]
    if not isinstance(raw, Mapping) and hasattr(raw, "item_id"):
        item_id = _identifier(getattr(raw, "item_id"), f"{label}.item_id")
        title = getattr(raw, "title", None)
        status = getattr(raw, "status", None)
        position = getattr(raw, "position", None)
        resolution_value = None
        getter = getattr(raw, "get", None)
        if callable(getter):
            resolution_value = _first(
                {field: getter(field) for field in _RESOLUTION_FIELDS}, 
                _RESOLUTION_FIELDS,
            )
        if resolution_value is None:
            attributes = getattr(raw, "attributes", None)
            if isinstance(attributes, Mapping):
                resolution_value = _first(attributes, _RESOLUTION_FIELDS)
        if resolution_value is None:
            to_dict = getattr(raw, "to_dict", None)
            if callable(to_dict):
                try:
                    data = to_dict()
                except Exception:
                    data = None
                if isinstance(data, Mapping):
                    resolution_value = _first(data, _RESOLUTION_FIELDS)
        resolution = (
            None
            if resolution_value is None
            else _identifier(resolution_value, f"{label}.resolution_number")
        )
        return {
            "item_id": item_id,
            "title": None if title is None else str(title),
            "status": status,
            "position": position,
            "resolution_number": resolution,
        }
    if isinstance(raw, (str, int)) and not isinstance(raw, bool):
        return {
            "item_id": _identifier(raw, f"{label}.item_id"),
            "title": None,
            "status": None,
            "position": None,
            "resolution_number": None,
        }
    if not isinstance(raw, Mapping):
        raise ValueError(f"{label}: must be an object or identifier")

    item_value = _first(raw, _ITEM_ID_FIELDS)
    if item_value is None:
        item_value = fallback_id
    if item_value is None:
        raise ValueError(f"{label}: missing item identity")
    item_id = _identifier(item_value, f"{label}.item_id")
    title_value = _first(raw, _TITLE_FIELDS)
    title = None if title_value is None else _text(title_value, f"{label}.title")
    status = _first(raw, ("status", "state"))
    position = _first(raw, ("position", "order", "index", "sequence"))
    if isinstance(position, bool) or not isinstance(position, int):
        position = None
    resolution_value = _first(raw, _RESOLUTION_FIELDS)
    resolution = (
        None
        if resolution_value is None
        else _identifier(resolution_value, f"{label}.resolution_number")
    )
    return {
        "item_id": item_id,
        "title": title or None,
        "status": status,
        "position": position,
        "resolution_number": resolution,
    }


def _identifier_key(value: Any) -> str:
    if value is None:
        return ""
    return _NON_ALNUM.sub("", str(value).lower())


def _title_key(value: Any) -> str:
    if value is None:
        return ""
    return _SPACE.sub(" ", _NON_ALNUM.sub(" ", str(value).lower())).strip()


def _action_sort_key(action: Mapping[str, Any]) -> tuple[str, str, str, str]:
    return (
        str(action.get("item_id") or ""),
        str(action.get("resolution_number") or ""),
        str(action.get("title") or ""),
        json.dumps(_plain(action), sort_keys=True, separators=(",", ":")),
    )


def link_agenda_to_minutes(
    agenda_items: Any = None, minutes_record: Any = None, **kwargs: Any
) -> MinutesLinkResults:
    """Link normalized minutes actions to prior AgendaDiff items.

    ``agenda_items`` may be an :class:`~subnet_contracts.sunlight.agenda_diff.AgendaDiffResult`,
    a snapshot mapping, a sequence of agenda items, or a single item.
    ``minutes_record`` may be a raw or normalized minutes record, a single
    action, or a sequence of records/actions.  Matching uses item identifiers
    first, then resolution numbers, then titles.  The returned list contains
    one link per matched action; unmatched records are available through
    ``unmatched_agenda_items`` and ``unmatched_actions``.
    """
    if agenda_items is None:
        for key in ("agenda", "agenda_records", "agenda_items"):
            if key in kwargs:
                agenda_items = kwargs.pop(key)
                break
    if minutes_record is None:
        for key in ("minutes", "minutes_records", "minutes_record", "record"):
            if key in kwargs:
                minutes_record = kwargs.pop(key)
                break
    if kwargs:
        unknown = ", ".join(sorted(kwargs))
        raise TypeError(f"unexpected keyword arguments: {unknown}")
    if agenda_items is None:
        raise TypeError("agenda_items: is required")
    if minutes_record is None:
        raise TypeError("minutes_record: is required")

    if _looks_like_minutes(agenda_items) and not _looks_like_minutes(minutes_record):
        agenda_items, minutes_record = minutes_record, agenda_items

    if isinstance(minutes_record, Mapping) or isinstance(
        minutes_record, (str, bytes, bytearray)
    ):
        normalized = normalize_minutes_record(minutes_record)
        if "actions" in normalized:
            actions = list(normalized["actions"])
        else:
            actions = [normalized]
    elif isinstance(minutes_record, Sequence):
        actions = []
        for index, record in enumerate(minutes_record):
            normalized = normalize_minutes_record(record)
            if "actions" in normalized:
                actions.extend(normalized["actions"])
            else:
                actions.append(normalized)
    else:
        raise TypeError("minutes_record: must be a minutes record or a sequence")

    raw_entries = _agenda_entries(agenda_items, "agenda_items")
    agenda: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, (fallback_id, raw) in enumerate(raw_entries):
        item = _agenda_item(raw, fallback_id, f"agenda_items[{index}]")
        if item["item_id"] in seen:
            continue
        seen.add(item["item_id"])
        agenda.append(item)

    candidates = []
    for item in agenda:
        item_key = _identifier_key(item["item_id"])
        resolution_key = _identifier_key(item["resolution_number"])
        candidates.append(
            {
                "item": item,
                "item_key": item_key,
                "resolution_key": resolution_key,
                "title_key": _title_key(item["title"]),
            }
        )

    links: list[_Record] = []
    matched_agenda_ids: set[str] = set()
    matched_action_indexes: set[int] = set()

    for action_index, action in enumerate(actions):
        action_item_key = _identifier_key(action.get("item_id"))
        action_resolution_key = _identifier_key(
            action.get("resolution_number")
        )
        action_title_key = _title_key(action.get("title"))
        best = None
        best_match = None
        for candidate in candidates:
            if action_item_key and action_item_key == candidate["item_key"]:
                best, best_match = candidate, "item_id"
                break
            if best is not None:
                continue
            if (
                action_item_key
                and action_item_key == candidate["resolution_key"]
            ) or (
                action_resolution_key
                and action_resolution_key == candidate["item_key"]
            ):
                best, best_match = candidate, "cross_reference"
            elif (
                action_resolution_key
                and action_resolution_key == candidate["resolution_key"]
            ):
                best, best_match = candidate, "resolution_number"
            elif (
                action_title_key
                and action_title_key == candidate["title_key"]
            ):
                best, best_match = candidate, "title"
        if best is None:
            continue
        item = best["item"]
        matched_agenda_ids.add(item["item_id"])
        matched_action_indexes.add(action_index)
        link = _Record(
            {
                "agenda_item_id": item["item_id"],
                "action_id": action.get("item_id")
                or action.get("resolution_number"),
                "match": best_match,
                "outcome": action.get("outcome"),
                "resolution_number": action.get("resolution_number")
                or item["resolution_number"],
                "title": action.get("title") or item["title"],
                "action": action,
                "agenda_item": dict(item),
            },
            aliases={
                "item_id": "agenda_item_id",
                "agenda_id": "agenda_item_id",
                "id": "agenda_item_id",
                "minutes_action_id": "action_id",
                "minutes_action": "action",
                "minutes": "action",
                "item": "agenda_item",
                "match_type": "match",
                "basis": "match",
                "matched_by": "match",
                "result": "outcome",
                "status": "outcome",
                "resolution": "resolution_number",
                "subject": "title",
            },
        )
        links.append(link)

    unmatched_agenda = [
        dict(item)
        for item in agenda
        if item["item_id"] not in matched_agenda_ids
    ]
    unmatched_actions = [
        action
        for index, action in enumerate(actions)
        if index not in matched_action_indexes
    ]
    unmatched_agenda.sort(key=lambda item: str(item["item_id"]))
    unmatched_actions.sort(key=_action_sort_key)
    return MinutesLinkResults(links, unmatched_agenda, unmatched_actions)