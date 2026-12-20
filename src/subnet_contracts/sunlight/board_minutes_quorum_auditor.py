"""Deterministic quorum audit of board meeting minutes (Sunlight).

:func:`auditBoardMinutesQuorum` compares the attendance recorded in board
meeting minutes against the quorum threshold each meeting declares and flags
every held meeting whose recorded attendance failed to reach it.  Only Python
standard library modules are used, and the audit performs no network, clock
or filesystem access.

Meetings
--------
``meetings`` is an iterable of mappings (any iterable is accepted; a mapping,
string or bytes object is rejected).  Each mapping describes one meeting:

* ``meeting_id`` (optional): string or integer identifier passed through
  unchanged, or ``None`` when the minutes give none;
* ``body`` (optional): name of the public body, whitespace collapsed; ``None``
  when omitted;
* ``meeting_date`` (optional): ISO date (``"2026-03-10"``, a ``date`` or a
  ``datetime``), normalized to ``"YYYY-MM-DD"``; ``None`` when omitted;
* ``status`` (optional, default ``"held"``): one of :data:`MEETING_STATUSES`;
  common spellings such as ``"canceled"`` are accepted.  Meetings recorded as
  cancelled or postponed were not held and are returned with
  ``quorum_met`` of ``None`` rather than being classified;
* ``attendance`` (required for held meetings): the recorded roster or a head
  count.  A roster is an iterable of entries, each a non-empty member-name
  string or a mapping.  For a mapping, the first present/membership field
  set (``present``, ``attended``, ``in_attendance``, ``is_present``,
  ``attending``) or else the first absence field set (``absent``,
  ``excused``, ``attendance_status``, ``status``, ``state`` -- see
  :data:`ATTENDANCE_FIELD_ALIASES`) says whether the member was present;
  values come from :data:`PRESENT_VALUES` and :data:`ABSENT_VALUES`, a boolean
  or 0/1.  A mapping with neither names a member record (via ``name`` or
  ``member``) who attended.  A roster that names the same member more than
  once counts that member once, present if any entry marks them present.  A
  plain integer is a head count instead; the optional ``members_absent`` is
  then added to obtain the recorded members.  The whole ``attendance`` value
  may also be a mapping of head counts, ``{"present": p, "absent": a}``, in
  which case ``p`` present members are counted; such a mapping cannot be
  confused with a roster because a roster is a list;
* a threshold alias -- see :data:`QUORUM_FIELDS`, first present non-``None``
  value wins.  An integer of at least 1 is a fixed threshold (a threshold
  larger than the roster simply cannot be reached and flags the meeting).  A
  float in ``(0, 1)``, an ``"a/b"`` / ``"a of b"`` string or a mapping
  ``{"numerator": a, "denominator": b}`` is a share of the recorded members
  (present plus absent, or the declared membership when greater), rounded
  up.  The text ``"simple majority"``/``"majority"`` means a majority of the
  recorded members, ``"unanimous"``/``"all"`` means everyone recorded, and
  ``"two thirds"`` and similar fractions are accepted.  The name of a field
  carried by the meeting itself (``"seats"``, ``"member_count"``) is read as
  that field's integer value.  ``quorum_requirement`` (the bylaw citation) is
  copied into the finding verbatim and never parsed as a threshold;
* when no threshold alias is present the policy falls back to
  :data:`DEFAULT_QUORUM_POLICY`: a simple majority of the recorded members,
  ``recorded // 2 + 1``.  For a head count that records only those present
  (no ``members_absent`` or membership total) the base is the head count and
  ``quorum_policy`` is :data:`QUORUM_POLICY_TEXT`;
* optional reference fields copied into the finding when present:
  ``seats``, ``members_present``, ``members_absent``, ``minutes_url``,
  ``source_url`` and ``quorum_requirement``.  ``members_present`` and
  ``members_absent`` must agree with the roster when both are given.  A
  meeting may also carry a membership total (see
  :data:`MEMBERS_TOTAL_FIELDS`: ``members_total``, ``total_members``,
  ``member_count``, ``eligible_members``, ``board_size``, ``council_size``,
  ``total_seats``, ``seats``), the number of eligible members, which widens
  the base for majority and share thresholds when it exceeds the recorded
  roster.

Findings
--------
:func:`auditBoardMinutesQuorum` returns one :class:`QuorumFinding` per input
meeting, in input order.  For a held meeting, ``attendance_count`` is the
number of members recorded present, ``quorum_threshold`` is the required
number, ``quorum_met`` is ``attendance_count >= quorum_threshold`` and
``shortfall`` is the number of additional members needed (``0`` when quorum
was met).  ``quorum_policy`` names the threshold rule applied (``"fixed"``,
``"fraction"``, ``"majority"``, ``"unanimous"`` or the default policy) and
``declared_threshold`` holds the declared threshold as normalized, ``None``
when the default applied.  A finding with ``quorum_met`` ``False``
(``finding.flagged``) is a meeting flagged for failing quorum.  Findings are
frozen dataclasses; :func:`findings_to_dicts` and :func:`audit_to_dict` render
them as plain, JSON-ready mappings, the latter with counts and a flag rate.

Only recorded facts are reported.  Attendance is counted at the meeting
level; individual members are never named, scored or ranked in a finding.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, fields
from datetime import date, datetime
from typing import Any

__all__ = [
    "ABSENT_VALUES",
    "ATTENDANCE_FIELD_ALIASES",
    "CLOSED_STATUSES",
    "DEFAULT_QUORUM_POLICY",
    "DEFAULT_QUORUM_POLICY_TEXT",
    "HELD_STATUSES",
    "MEETING_STATUSES",
    "MEMBERS_TOTAL_FIELDS",
    "OUTCOMES",
    "PRESENT_VALUES",
    "QUORUM_FIELDS",
    "QUORUM_POLICY_TEXT",
    "STATUS_CANCELLED",
    "STATUS_HELD",
    "STATUS_POSTPONED",
    "QuorumFinding",
    "auditBoardMinutesQuorum",
    "audit_to_dict",
    "findings_to_dicts",
]

STATUS_HELD = "held"
STATUS_CANCELLED = "cancelled"
STATUS_POSTPONED = "postponed"
#: Outcomes of a quorum audit of one held meeting.
OUTCOMES = ("quorum_met", "quorum_not_met")
#: Values accepted for a meeting's ``status`` field.
MEETING_STATUSES = (STATUS_HELD, STATUS_CANCELLED, STATUS_POSTPONED)
HELD_STATUSES = (STATUS_HELD,)
CLOSED_STATUSES = (STATUS_CANCELLED, STATUS_POSTPONED)
#: Policy applied when a meeting declares no threshold: a simple majority of
#: the recorded members (present plus absent), ``recorded // 2 + 1``.
DEFAULT_QUORUM_POLICY = "simple_majority"
DEFAULT_QUORUM_POLICY_TEXT = "simple majority of recorded members (present plus absent)"
#: Policy applied to a head count that records only those present.
QUORUM_POLICY_TEXT = "simple majority of the members counted as present"

#: Field names accepted for the declared quorum threshold, in priority order.
QUORUM_FIELDS = (
    "quorum_threshold",
    "quorum_required",
    "quorum",
    "quorum_size",
    "quorum_count",
    "quorum_min",
    "quorum_minimum",
    "minimum_quorum",
    "required_quorum",
    "required_members",
    "min_members",
    "minimum_members",
)

#: Field names accepted for the meeting's eligible membership, in priority
#: order.  Used only to widen the base of majority and share thresholds.
MEMBERS_TOTAL_FIELDS = (
    "members_total",
    "total_members",
    "member_count",
    "eligible_members",
    "board_size",
    "council_size",
    "total_seats",
    "seats",
)

#: Head-count keys accepted in a mapping ``attendance`` value.
_HEAD_COUNT_PRESENT_KEYS = ("present", "members_present", "attended", "attending", "in_attendance")
_HEAD_COUNT_ABSENT_KEYS = ("absent", "members_absent", "excused", "not_present")

#: Attendance field names for one roster entry, in priority order.  A
#: present/membership field decides whether the member was present; an
#: absence field is consulted only when no present/membership field is set.
ATTENDANCE_FIELD_ALIASES: Mapping[str, tuple[str, ...]] = {
    "present": ("present", "attended", "in_attendance", "is_present", "attending"),
    "absent": ("absent", "excused", "attendance_status", "status", "state"),
}

#: Values that mark a roster member as present or not present.
PRESENT_VALUES = frozenset(
    {"present", "p", "yes", "y", "true", "1", "aye", "attended", "in attendance"}
)
ABSENT_VALUES = frozenset(
    {
        "absent",
        "a",
        "no",
        "n",
        "false",
        "0",
        "excused",
        "not present",
        "not_present",
        "notpresent",
        "apologies",
        "regrets",
        "left early",
        "left_early",
    }
)

_STATUS_ALIASES = {
    "held": STATUS_HELD,
    "meeting held": STATUS_HELD,
    "convened": STATUS_HELD,
    "occurred": STATUS_HELD,
    "completed": STATUS_HELD,
    "cancelled": STATUS_CANCELLED,
    "canceled": STATUS_CANCELLED,
    "cancel": STATUS_CANCELLED,
    "postponed": STATUS_POSTPONED,
    "postpone": STATUS_POSTPONED,
    "deferred": STATUS_POSTPONED,
    "rescheduled": STATUS_POSTPONED,
}

_NUMBER_WORDS = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
}
_MAJORITY_TEXTS = frozenset({"majority", "simple majority", "plain majority"})
_UNANIMOUS_TEXTS = frozenset({"unanimous", "all", "all members", "all of the members"})
_SPACE = re.compile(r"\s+")
# A trailing noun such as "members", "seats" or "of the board" may follow a
# written fraction ("2/3 of the members", "three of five trustees").
_MEMBER_NOUNS = (
    r"(?:members?|seats?|trustees?|councillors?|councilors?|board|commissioners?|supervisors?)"
)
_TRAILING_NOUN = rf"(?:\s+(?:of\s+the\s+)?{_MEMBER_NOUNS})?"
# "2/3", "2/3 of the board", "3 of 5 members", "2 of 3"
_FRACTION_PHRASE = re.compile(
    rf"^(?P<num>\d+)\s*(?:/|of(?:\s+the)?)\s*(?P<den>\d+){_TRAILING_NOUN}$"
)
# "two thirds", "2 thirds of the board", "three fifths".  The ordinal names
# the denominator ("two thirds" is 2/3); the leading number is the numerator
# and means one when omitted ("thirds").
_FRACTION_THIRDS = re.compile(
    r"^(?:(?P<num>[a-z]+|\d+)\s+)?"
    r"(?P<ord>thirds?|fifths?|quarters?|sixths?|eighths?|tenths?)"
    rf"(?:\s+(?:of\s+the\s+)?{_MEMBER_NOUNS})?$"
)

_ORDINAL_VALUES = {
    "third": 3,
    "thirds": 3,
    "fifth": 5,
    "fifths": 5,
    "quarter": 4,
    "quarters": 4,
    "sixth": 6,
    "sixths": 6,
    "eighth": 8,
    "eighths": 8,
    "tenth": 10,
    "tenths": 10,
}


def _clean(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{label} must be a string")
    text = _SPACE.sub(" ", value).strip()
    if not text:
        raise ValueError(f"{label} must be a non-empty string")
    return text


def _optional_meeting_id(value: Any, label: str) -> Any:
    """Identity is passed through unchanged so callers can join on it."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise TypeError(f"{label} must be a string or an integer")
    if isinstance(value, str) and not value.strip():
        raise ValueError(f"{label} must be a non-empty string")
    return value


def _optional_text(value: Any, label: str) -> str | None:
    if value is None:
        return None
    return _clean(value, label)


def _optional_iso_date(value: Any, label: str) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if not isinstance(value, str):
        raise TypeError(f"{label} must be an ISO date string, a date or a datetime")
    try:
        return date.fromisoformat(value.strip()).isoformat()
    except ValueError:
        raise ValueError(
            f"{label} must be an ISO date string (YYYY-MM-DD), got {value!r}"
        ) from None


def _status(value: Any, label: str) -> str:
    if value is None:
        return STATUS_HELD
    if not isinstance(value, str):
        raise TypeError(f"{label} must be a string")
    key = _SPACE.sub(" ", value).strip().casefold()
    if not key:
        raise ValueError(f"{label} must be a non-empty string")
    try:
        return _STATUS_ALIASES[key]
    except KeyError:
        raise ValueError(
            f"{label} must be one of {MEETING_STATUSES}, got {value!r}"
        ) from None


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _require_int(value: Any, label: str, *, minimum: int, maximum: int | None = None) -> int:
    if not _is_int(value):
        raise TypeError(f"{label} must be an int")
    if value < minimum or (maximum is not None and value > maximum):
        upper = "" if maximum is None else f" and at most {maximum}"
        raise ValueError(f"{label} must be at least {minimum}{upper}, got {value}")
    return value


# --- attendance -----------------------------------------------------------


def _presence_flag(value: Any, label: str) -> int | None:
    """Return 1 (present), 0 (absent), or None for a blank string value."""
    if isinstance(value, bool):
        return 1 if value else 0
    if _is_int(value):
        if value in (0, 1):
            return value
        raise ValueError(f"{label} must be a boolean, 0/1 or a string, got {value}")
    if isinstance(value, str):
        key = _SPACE.sub(" ", value).strip().casefold()
        if key == "":
            return None
        if key in PRESENT_VALUES:
            return 1
        if key in ABSENT_VALUES:
            return 0
        raise ValueError(f"{label} is not a recognized attendance value: {value!r}")
    raise TypeError(f"{label} must be a boolean, 0/1 or a string")


def _absence_flag(value: Any, label: str) -> int | None:
    """Interpret an absence field such as ``absent``, ``excused`` or ``status``.

    A truthy boolean, 1 or an absence word means the member was absent; a
    falsy boolean, 0 or a presence word means the member was present.  A
    blank string returns ``None`` so the next field can be consulted.
    """
    if isinstance(value, bool):
        return 0 if value else 1
    if _is_int(value):
        if value in (0, 1):
            return 1 - value
        raise ValueError(f"{label} must be a boolean, 0/1 or a string, got {value}")
    if isinstance(value, str):
        key = _SPACE.sub(" ", value).strip().casefold()
        if key == "":
            return None
        if key in ABSENT_VALUES:
            return 0
        if key in PRESENT_VALUES:
            return 1
        raise ValueError(f"{label} is not a recognized attendance value: {value!r}")
    raise TypeError(f"{label} must be a boolean, 0/1 or a string")


def _entry_presence(entry: Any, label: str) -> int:
    """Return 1 for a present roster member and 0 for an absent one."""
    if isinstance(entry, str):
        if not entry.strip():
            raise ValueError(f"{label} must be a non-empty member name")
        return 1
    if not isinstance(entry, Mapping):
        raise TypeError(f"{label} must be a member name or a mapping")
    for name in ("name", "member"):
        if name in entry and entry[name] is not None:
            value = entry[name]
            if not isinstance(value, str):
                raise TypeError(f"{label}.{name} must be a string")
            if not value.strip():
                raise ValueError(f"{label}.{name} must be a non-empty member name")
    for name in ATTENDANCE_FIELD_ALIASES["present"]:
        if entry.get(name) is not None:
            flag = _presence_flag(entry[name], f"{label}.{name}")
            if flag is not None:
                return flag
    for name in ATTENDANCE_FIELD_ALIASES["absent"]:
        if entry.get(name) is not None:
            flag = _absence_flag(entry[name], f"{label}.{name}")
            if flag is not None:
                return flag
    # A member on the roster without an explicit flag attended the meeting.
    return 1


def _member_key(entry: Any) -> str | None:
    if isinstance(entry, str):
        return _SPACE.sub(" ", entry).strip().casefold()
    if isinstance(entry, Mapping):
        for name in ("name", "member"):
            value = entry.get(name)
            if isinstance(value, str) and value.strip():
                return _SPACE.sub(" ", value).strip().casefold()
    return None


def _roster_attendance(roster: Sequence[Any], label: str) -> tuple[int, int]:
    """(present, absent) for a roster, counting each named member once."""
    counts: dict[str, int] = {}
    anonymous = 0
    for index, entry in enumerate(roster):
        present = _entry_presence(entry, f"{label}[{index}]")
        key = _member_key(entry)
        if key is None:
            anonymous += 1
            key = f"\x00anonymous:{anonymous}"
        # A member listed more than once counts once and is present if any
        # of the member's entries marks them present.
        counts[key] = max(counts.get(key, 0), present)
    present_count = sum(counts.values())
    return present_count, len(counts) - present_count


def _attendance_counts(record: Mapping[str, Any], label: str) -> tuple[int, int, int | None]:
    """Return (present, absent, eligible_members) for a held meeting.

    ``eligible_members`` is the declared membership total when the meeting
    gives one that is at least the number of people on the attendance record;
    otherwise it is ``None`` and the attendance record itself is the base.
    """
    if record.get("attendance") is None:
        raise ValueError(f"{label} is missing 'attendance'")
    attendance = record["attendance"]

    eligible: int | None = None
    eligible_field: str | None = None
    for name in MEMBERS_TOTAL_FIELDS:
        if record.get(name) is not None:
            eligible = _require_int(record[name], f"{label}.{name}", minimum=1)
            eligible_field = name
            break

    if _is_int(attendance):
        present = _require_int(attendance, f"{label}.attendance", minimum=0)
        absent = 0
        if record.get("members_absent") is not None:
            absent = _require_int(record["members_absent"], f"{label}.members_absent", minimum=0)
        if record.get("members_present") is not None:
            declared = _require_int(
                record["members_present"], f"{label}.members_present", minimum=0
            )
            if declared != present:
                raise ValueError(
                    f"{label}: members_present {declared} disagrees with attendance {present}"
                )
        recorded = present + absent
    elif isinstance(attendance, Mapping):
        # A head-count mapping such as {"present": 3, "absent": 1}.  A roster
        # is always a list, so a mapping at this level is never a roster.
        present = absent = None
        for name in _HEAD_COUNT_PRESENT_KEYS:
            if attendance.get(name) is not None:
                present = _require_int(attendance[name], f"{label}.attendance[{name!r}]", minimum=0)
                break
        for name in _HEAD_COUNT_ABSENT_KEYS:
            if attendance.get(name) is not None:
                absent = _require_int(attendance[name], f"{label}.attendance[{name!r}]", minimum=0)
                break
        unknown = set(attendance) - (
            set(_HEAD_COUNT_PRESENT_KEYS) | set(_HEAD_COUNT_ABSENT_KEYS)
        )
        if present is None:
            raise ValueError(
                f"{label}.attendance must record a present count "
                f"(one of {_HEAD_COUNT_PRESENT_KEYS})"
            )
        if unknown:
            raise ValueError(
                f"{label}.attendance has unrecognized keys {sorted(unknown)}; expected keys "
                f"from {_HEAD_COUNT_PRESENT_KEYS + _HEAD_COUNT_ABSENT_KEYS}"
            )
        absent = absent or 0
        if record.get("members_present") is not None:
            declared = _require_int(
                record["members_present"], f"{label}.members_present", minimum=0
            )
            if declared != present:
                raise ValueError(
                    f"{label}: members_present {declared} disagrees with attendance {present}"
                )
        if record.get("members_absent") is not None:
            declared = _require_int(
                record["members_absent"], f"{label}.members_absent", minimum=0
            )
            if declared != absent:
                raise ValueError(
                    f"{label}: members_absent {declared} disagrees with attendance {absent}"
                )
        recorded = present + absent
    elif isinstance(attendance, (str, bytes, bytearray)) or not isinstance(attendance, Iterable):
        raise TypeError(f"{label}.attendance must be a head count or a roster list")
    else:
        roster = list(attendance)
        if not roster:
            raise ValueError(f"{label}.attendance must list at least one member")
        present, absent = _roster_attendance(roster, f"{label}.attendance")
        recorded = present + absent
        declared_present = record.get("members_present")
        if declared_present is not None:
            _require_int(declared_present, f"{label}.members_present", minimum=0)
            if declared_present != present:
                raise ValueError(
                    f"{label}: members_present {declared_present} disagrees with the attendance "
                    f"roster ({present} present)"
                )
        declared_absent = record.get("members_absent")
        if declared_absent is not None:
            _require_int(declared_absent, f"{label}.members_absent", minimum=0)
            if declared_absent != absent:
                raise ValueError(
                    f"{label}: members_absent {declared_absent} disagrees with the attendance "
                    f"roster ({absent} absent)"
                )

    if eligible is not None and eligible < recorded:
        raise ValueError(
            f"{label}.{eligible_field}: membership total {eligible} is smaller than the "
            f"{recorded} members on the attendance record"
        )
    return present, absent, eligible


# --- quorum threshold -----------------------------------------------------


def _majority(recorded: int) -> int:
    return recorded // 2 + 1


def _share_threshold(numerator: int, denominator: int, recorded: int, label: str) -> int:
    if numerator <= 0 or denominator <= 0:
        raise ValueError(f"{label} must be a positive fraction of the recorded members")
    if numerator > denominator:
        raise ValueError(f"{label} is a fraction greater than one")
    return max(1, -(-numerator * recorded // denominator))


def _word_or_digit(text: str) -> int | None:
    if text.isdigit():
        return int(text)
    return _NUMBER_WORDS.get(text)


def _written_threshold(text: str, *, recorded: int, label: str) -> tuple[int, str, Any]:
    """Parse a written quorum description such as ``"two thirds"``."""
    # Hyphenated forms ("two-thirds", "2-thirds") read the same as spaced ones.
    key = _SPACE.sub(" ", text.replace("-", " ")).strip().casefold()
    if not key:
        raise ValueError(f"{label} must not be blank")

    for pattern in (_FRACTION_PHRASE, _FRACTION_THIRDS):
        match = pattern.match(key)
        if match is None:
            continue
        if pattern is _FRACTION_PHRASE:
            numerator = int(match.group("num"))
            denominator = int(match.group("den"))
        else:
            numerator_text = match.group("num")
            numerator = 1 if numerator_text is None else _word_or_digit(numerator_text)
            # The ordinal names the denominator: "two thirds" is 2/3.
            denominator = _ORDINAL_VALUES[match.group("ord")]
        if numerator is None:  # pragma: no cover - regex constrains
            raise ValueError(f"{label} is not a recognized quorum threshold: {text!r}")
        threshold = _share_threshold(numerator, denominator, recorded, label)
        common = math.gcd(numerator, denominator)
        return threshold, "fraction", (numerator // common, denominator // common)

    if key in _MAJORITY_TEXTS:
        return _majority(recorded), "majority", text
    if key in _UNANIMOUS_TEXTS:
        return recorded, "unanimous", text
    if key.isdigit():
        value = int(key)
        if value < 1:
            raise ValueError(f"{label} must be at least 1, got {text!r}")
        return value, "fixed", value

    raise ValueError(f"{label} is not a recognized quorum threshold: {text!r}")


def _field_reference(
    record: Mapping[str, Any], raw: Any, *, label: str
) -> tuple[int, Any] | None:
    """Resolve a threshold given as the name of a field the meeting carries.

    ``"seats"`` on a meeting with ``seats=7`` means a threshold of 7.  Only a
    string naming another key of ``record`` whose value is an integer counts;
    anything else returns ``None`` so the value is parsed as written instead.
    """
    if not isinstance(raw, str) or raw not in record or raw in QUORUM_FIELDS:
        return None
    candidate = record[raw]
    if not _is_int(candidate):
        return None
    if candidate < 1:
        raise ValueError(f"{label} (field {raw!r}) must be at least 1, got {candidate}")
    return candidate, raw


def _resolve_threshold(
    record: Mapping[str, Any], label: str, *, recorded: int, eligible: int | None
) -> tuple[int, str, Any]:
    """Return ``(threshold, policy, raw_value)`` for a held meeting.

    ``recorded`` is the number of people on the attendance record (present
    plus absent) and ``eligible`` the declared membership total when larger.
    Majority and share thresholds are computed over the larger of the two;
    a fixed threshold is used as declared.  ``raw_value`` is the normalized
    declared threshold, or ``None`` when the default policy applied.
    """
    base = recorded if eligible is None else max(recorded, eligible)
    for field_name in QUORUM_FIELDS:
        if record.get(field_name) is None:
            continue
        raw = record[field_name]
        field_label = f"{label}.{field_name}"
        if isinstance(raw, bool):
            raise TypeError(f"{field_label} must be an int, a float, a string or a mapping")
        if _is_int(raw):
            if raw < 1:
                raise ValueError(f"{field_label} must be at least 1, got {raw}")
            return raw, "fixed", raw
        if isinstance(raw, float):
            if not (0.0 < raw < 1.0):
                raise ValueError(
                    f"{field_label} as a share must be greater than 0 and less than 1, got {raw}"
                )
            threshold = max(1, -(-raw * base // 1))
            return int(threshold), "fraction", raw
        if isinstance(raw, str):
            reference = _field_reference(record, raw, label=field_label)
            if reference is not None:
                value, field_name = reference
                return value, "fixed", field_name
            return _written_threshold(raw, recorded=base, label=field_label)
        if isinstance(raw, Mapping):
            if "count" in raw:
                count = _require_int(raw["count"], f"{field_label}.count", minimum=1)
                return count, "fixed", count
            if "numerator" in raw and "denominator" in raw:
                numerator = _require_int(raw["numerator"], f"{field_label}.numerator", minimum=1)
                denominator = _require_int(
                    raw["denominator"], f"{field_label}.denominator", minimum=1
                )
                threshold = _share_threshold(numerator, denominator, base, field_label)
                return threshold, "fraction", {"numerator": numerator, "denominator": denominator}
            raise ValueError(f"{field_label} must have 'count' or 'numerator' and 'denominator'")
        raise TypeError(f"{field_label} must be an int, a float, a string or a mapping")

    # ``quorum_requirement`` is the bylaw reference (for example a citation
    # or quoted rule).  It is copied into the finding verbatim and never
    # parsed as a threshold; a meeting that declares its quorum puts the
    # number in one of the fields in ``QUORUM_FIELDS``.
    if eligible is None and "attendance" in record and _is_int(record["attendance"]):
        # A head count of those present tells nothing about absences, so the
        # majority is taken over the members counted as present.
        return _majority(recorded), QUORUM_POLICY_TEXT, None
    return _majority(base), DEFAULT_QUORUM_POLICY, None


# --- finding --------------------------------------------------------------


@dataclass(frozen=True)
class QuorumFinding:
    """The quorum audit of one board meeting.

    ``quorum_met`` is ``True`` when the recorded attendance reached the
    declared threshold and ``False`` when it did not; a finding with
    ``quorum_met`` of ``False`` is flagged as a meeting that failed quorum.
    For a meeting that was not held (cancelled or postponed) the attendance,
    threshold, ``quorum_met`` and ``shortfall`` fields are ``None``.

    ``declared_threshold`` is the threshold the meeting declared, normalized
    (an int, a reduced ``(numerator, denominator)`` pair, a float share, a
    ``{"numerator", "denominator"}`` mapping, a field name or the written
    text), or ``None`` when the default policy applied.  ``quorum_requirement``
    is the bylaw reference copied verbatim from the input when present.
    """

    meeting_id: Any
    body: str | None
    meeting_date: str | None
    status: str
    attendance_count: int | None
    quorum_threshold: int | None
    quorum_met: bool | None
    shortfall: int | None
    quorum_policy: str | None
    seats: int | None = None
    members_present: int | None = None
    members_absent: int | None = None
    minutes_url: str | None = None
    source_url: str | None = None
    quorum_requirement: Any = None
    declared_threshold: Any = None

    @property
    def flagged(self) -> bool:
        """``True`` when the meeting was held and its attendance failed quorum."""
        return self.quorum_met is False

    @property
    def passed(self) -> bool:
        """``True`` when the meeting was held and its attendance met quorum."""
        return self.quorum_met is True

    def to_dict(self) -> dict[str, Any]:
        """Return the finding as a plain, JSON-ready mapping."""
        data = {field.name: getattr(self, field.name) for field in fields(QuorumFinding)}
        data["flagged"] = self.flagged
        return data


def findings_to_dicts(findings: Iterable[QuorumFinding]) -> list[dict[str, Any]]:
    """Return ``to_dict()`` mappings for each finding in ``findings``."""
    return [finding.to_dict() for finding in findings]


def _flagged_summary(finding: QuorumFinding) -> dict[str, Any]:
    return {
        "meeting_id": finding.meeting_id,
        "body": finding.body,
        "meeting_date": finding.meeting_date,
        "attendance_count": finding.attendance_count,
        "quorum_threshold": finding.quorum_threshold,
        "shortfall": finding.shortfall,
    }


def audit_to_dict(findings: Iterable[QuorumFinding]) -> dict[str, Any]:
    """Summarize ``findings`` as a JSON-ready report.

    The report holds every finding in input order (``findings``), a minimal
    summary of each flagged meeting in input order (``flagged``), counts by
    outcome (``counts``) and the share of audited meetings that failed quorum
    rounded to six decimals (``flag_rate``, ``None`` when none was audited).
    Flagged summaries describe the meeting only and never name a member.
    """
    items = list(findings)
    held = [finding for finding in items if finding.status == STATUS_HELD]
    flagged = [finding for finding in held if finding.flagged]
    return {
        "findings": [finding.to_dict() for finding in items],
        "flagged": [_flagged_summary(finding) for finding in flagged],
        "counts": {
            "total": len(items),
            "held": len(held),
            "skipped": len(items) - len(held),
            "quorum_met": len(held) - len(flagged),
            "quorum_not_met": len(flagged),
        },
        "flag_rate": round(len(flagged) / len(held), 6) if held else None,
    }


# --- audit ----------------------------------------------------------------


def _audit_one(record: Any, index: int) -> QuorumFinding:
    label = f"meeting {index}"
    if not isinstance(record, Mapping):
        raise TypeError(f"{label} must be a mapping")

    meeting_id = _optional_meeting_id(record.get("meeting_id"), f"{label}.meeting_id")
    body = _optional_text(record.get("body"), f"{label}.body")
    meeting_date = _optional_iso_date(record.get("meeting_date"), f"{label}.meeting_date")
    status = _status(record.get("status"), f"{label}.status")
    seats = record.get("seats")
    if seats is not None:
        seats = _require_int(seats, f"{label}.seats", minimum=1)
    minutes_url = _optional_text(record.get("minutes_url"), f"{label}.minutes_url")
    source_url = _optional_text(record.get("source_url"), f"{label}.source_url")
    quorum_requirement = record.get("quorum_requirement")

    if status != STATUS_HELD:
        return QuorumFinding(
            meeting_id=meeting_id,
            body=body,
            meeting_date=meeting_date,
            status=status,
            attendance_count=None,
            quorum_threshold=None,
            quorum_met=None,
            shortfall=None,
            quorum_policy=None,
            seats=seats,
            minutes_url=minutes_url,
            source_url=source_url,
            quorum_requirement=quorum_requirement,
        )

    present, absent, eligible = _attendance_counts(record, label)
    recorded = present + absent
    threshold, policy, raw_threshold = _resolve_threshold(
        record, label, recorded=recorded, eligible=eligible
    )
    met = present >= threshold
    return QuorumFinding(
        meeting_id=meeting_id,
        body=body,
        meeting_date=meeting_date,
        status=status,
        attendance_count=present,
        quorum_threshold=threshold,
        quorum_met=met,
        shortfall=0 if met else threshold - present,
        quorum_policy=policy,
        seats=seats,
        members_present=present,
        members_absent=absent,
        minutes_url=minutes_url,
        source_url=source_url,
        quorum_requirement=quorum_requirement,
        declared_threshold=raw_threshold,
    )


def auditBoardMinutesQuorum(meetings: Iterable[Mapping[str, Any]]) -> list[QuorumFinding]:
    """Audit ``meetings`` for quorum and return one finding per meeting.

    ``meetings`` is an iterable of mappings shaped as described in the module
    docstring.  Held meetings are compared against their declared quorum
    threshold (or the default simple majority of recorded members) and
    meetings whose recorded attendance fell short are flagged, with
    ``quorum_met`` ``False`` and a positive ``shortfall``.  Cancelled and
    postponed meetings are returned with their recorded status and no quorum
    classification.  Findings are returned in input order, the input is never
    mutated, and the same input always yields equal findings.
    """
    if isinstance(meetings, Mapping) or isinstance(meetings, (str, bytes, bytearray)):
        raise TypeError("meetings must be an iterable of mappings")
    return [_audit_one(record, index) for index, record in enumerate(meetings)]
