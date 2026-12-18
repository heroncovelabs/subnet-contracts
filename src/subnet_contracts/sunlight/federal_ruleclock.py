"""RuleClock: public-comment deadline countdowns for federal proposed rules.

Two raw payload shapes are accepted:

- Federal Register API documents (``document_number``, ``title``, ``type``,
  ``agencies``, ``publication_date``, ``comments_close_on``, ``docket_ids``,
  ``abstract``);
- Regulations.gov API documents (``{"data": {"id": ..., "attributes": {...}}}``
  with ``title``, ``documentType``, ``agencyId``, ``docketId``,
  ``postedDate``, ``commentEndDate``, ``summary``).

Normalisation yields a canonical, JSON-compatible record whose content does
not depend on input key or list order. A Federal Register close date is a
calendar date; comments are accepted until 11:59:59 PM Eastern Time on that
date, which is converted to UTC with the US daylight saving rules in force
since 2007. A Regulations.gov ``commentEndDate`` is already an instant.

Pilot tags record which US states (``state:XX``) and congressional districts
(``district:XX-NN``, ``district:XX-AL``) a rule's title or summary text names.
Every computation takes its clock as an argument, so results are
deterministic and carry no commentary on the rule's substance.
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from datetime import date, datetime, timedelta, timezone
from typing import Any

__all__ = [
    "normalize_federal_rule",
    "compute_comment_countdown",
    "diff_federal_rules",
]

DEFAULT_CLOSING_SOON_SECONDS = 7 * 86_400

_STATE_NAMES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas",
    "CA": "California", "CO": "Colorado", "CT": "Connecticut",
    "DE": "Delaware", "DC": "District of Columbia", "FL": "Florida",
    "GA": "Georgia", "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois",
    "IN": "Indiana", "IA": "Iowa", "KS": "Kansas", "KY": "Kentucky",
    "LA": "Louisiana", "ME": "Maine", "MD": "Maryland", "MA": "Massachusetts",
    "MI": "Michigan", "MN": "Minnesota", "MS": "Mississippi", "MO": "Missouri",
    "MT": "Montana", "NE": "Nebraska", "NV": "Nevada", "NH": "New Hampshire",
    "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York",
    "NC": "North Carolina", "ND": "North Dakota", "OH": "Ohio",
    "OK": "Oklahoma", "OR": "Oregon", "PA": "Pennsylvania",
    "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota",
    "TN": "Tennessee", "TX": "Texas", "UT": "Utah", "VT": "Vermont",
    "VA": "Virginia", "WA": "Washington", "WV": "West Virginia",
    "WI": "Wisconsin", "WY": "Wyoming",
}
_NAME_TO_CODE = {name.lower(): code for code, name in _STATE_NAMES.items()}
_NAME_TO_CODE["washington, d.c."] = "DC"
_NAME_TO_CODE["washington, dc"] = "DC"
# Longest names first so "West Virginia" wins over "Virginia" and
# "Washington, D.C." wins over "Washington".
_STATE_PATTERN = re.compile(
    r"(?<![\w.])("
    + "|".join(re.escape(name) for name in sorted(_NAME_TO_CODE, key=len, reverse=True))
    + r")(?!\w)",
    re.IGNORECASE,
)
_DISTRICT_PATTERN = re.compile(r"\b([A-Z]{2})-(\d{1,2}|AL)\b")
_PILOT_PATTERN = re.compile(r"([A-Z]{2})(?:-(\d{1,2}|AL))?")

_DIFF_FIELDS = (
    "title",
    "document_type",
    "agencies",
    "docket_ids",
    "publication_date",
    "comment_close_utc",
    "pilot_tags",
)


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label}: must be a non-empty string")
    return " ".join(value.split())


def _optional_text(value: Any, label: str) -> str | None:
    return None if value is None else _text(value, label)


def _text_list(value: Any, label: str) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (str, Mapping)) or not isinstance(value, Iterable):
        value = [value]
    items = []
    for index, item in enumerate(value):
        if isinstance(item, Mapping):
            item = item.get("name")
        items.append(_text(item, f"{label}[{index}]"))
    return sorted(set(items))


def _parse_instant(value: Any, label: str) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    else:
        text = _text(value, label)
        if text.endswith(("Z", "z")):
            text = text[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            raise ValueError(f"{label}: must be an ISO 8601 timestamp") from None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{label}: must include a UTC offset")
    return parsed.astimezone(timezone.utc)


def _format_instant(moment: datetime) -> str:
    return moment.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _parse_date(value: Any, label: str) -> date:
    text = _text(value, label)
    try:
        return date.fromisoformat(text[:10]) if "T" in text else date.fromisoformat(text)
    except ValueError:
        raise ValueError(f"{label}: must be an ISO 8601 date") from None


def _nth_sunday(year: int, month: int, n: int) -> date:
    first = date(year, month, 1)
    first_sunday = first + timedelta(days=(6 - first.weekday()) % 7)
    return first_sunday + timedelta(weeks=n - 1)


def _eastern_close_instant(close_date: date) -> datetime:
    """Return 11:59:59 PM US Eastern Time on ``close_date`` as a UTC instant."""
    dst_start = _nth_sunday(close_date.year, 3, 2)
    dst_end = _nth_sunday(close_date.year, 11, 1)
    offset_hours = 4 if dst_start <= close_date < dst_end else 5
    local_end = datetime.combine(close_date, datetime.min.time()).replace(
        hour=23, minute=59, second=59, tzinfo=timezone.utc
    )
    return local_end + timedelta(hours=offset_hours)


def _parse_pilots(pilot_jurisdictions: Iterable[str] | None) -> tuple[set[str], set[str]] | None:
    if pilot_jurisdictions is None:
        return None
    if isinstance(pilot_jurisdictions, str):
        raise ValueError("pilot_jurisdictions: must be an iterable of codes, not a string")
    states: set[str] = set()
    districts: set[str] = set()
    for entry in pilot_jurisdictions:
        code = _text(entry, "pilot_jurisdictions").upper()
        match = _PILOT_PATTERN.fullmatch(code)
        if match is None or match.group(1) not in _STATE_NAMES:
            raise ValueError(f"pilot_jurisdictions: unknown jurisdiction {entry!r}")
        if match.group(2) is None:
            states.add(code)
        else:
            districts.add(_district_code(match.group(1), match.group(2)))
    return states, districts


def _district_code(state: str, number: str) -> str:
    return f"{state}-{number if number == 'AL' else number.zfill(2)}"


def _pilot_tags(texts: Iterable[str], pilots: tuple[set[str], set[str]] | None) -> list[str]:
    tags: set[str] = set()
    for text in texts:
        for match in _STATE_PATTERN.finditer(text):
            state = _NAME_TO_CODE[" ".join(match.group(1).lower().split())]
            if pilots is None or state in pilots[0]:
                tags.add(f"state:{state}")
        for state, number in _DISTRICT_PATTERN.findall(text):
            if state not in _STATE_NAMES:
                continue
            district = _district_code(state, number)
            if pilots is None or state in pilots[0] or district in pilots[1]:
                tags.add(f"district:{district}")
    return sorted(tags)


def _from_federal_register(payload: Mapping[str, Any]) -> tuple[dict[str, Any], list[str]]:
    close = payload.get("comments_close_on")
    publication = payload.get("publication_date")
    record = {
        "source": "federal_register",
        "document_id": _text(payload.get("document_number"), "document_number"),
        "title": _text(payload.get("title"), "title"),
        "document_type": _optional_text(payload.get("type"), "type"),
        "agencies": _text_list(payload.get("agencies"), "agencies"),
        "docket_ids": _text_list(payload.get("docket_ids"), "docket_ids"),
        "publication_date": None
        if publication is None
        else _parse_date(publication, "publication_date").isoformat(),
        "comment_close_utc": None
        if close is None
        else _format_instant(_eastern_close_instant(_parse_date(close, "comments_close_on"))),
    }
    abstract = _optional_text(payload.get("abstract"), "abstract")
    return record, [record["title"]] + ([abstract] if abstract else [])


def _from_regulations_gov(payload: Mapping[str, Any]) -> tuple[dict[str, Any], list[str]]:
    data = payload["data"]
    if not isinstance(data, Mapping):
        raise ValueError("data: must be an object")
    attributes = data.get("attributes")
    if not isinstance(attributes, Mapping):
        raise ValueError("data.attributes: must be an object")
    close = attributes.get("commentEndDate")
    posted = attributes.get("postedDate")
    record = {
        "source": "regulations_gov",
        "document_id": _text(data.get("id"), "data.id"),
        "title": _text(attributes.get("title"), "title"),
        "document_type": _optional_text(attributes.get("documentType"), "documentType"),
        "agencies": _text_list(attributes.get("agencyId"), "agencyId"),
        "docket_ids": _text_list(attributes.get("docketId"), "docketId"),
        "publication_date": None
        if posted is None
        else _parse_date(posted, "postedDate").isoformat(),
        "comment_close_utc": None
        if close is None
        else _format_instant(_parse_instant(close, "commentEndDate")),
    }
    summary = _optional_text(attributes.get("summary"), "summary")
    return record, [record["title"]] + ([summary] if summary else [])


def normalize_federal_rule(
    payload: Mapping[str, Any],
    *,
    pilot_jurisdictions: Iterable[str] | None = None,
) -> dict[str, Any]:
    """Normalise a Federal Register or Regulations.gov proposed rule payload.

    ``pilot_jurisdictions`` restricts pilot tags to the given USPS state codes
    (which also admit all of that state's districts) and district codes such
    as ``"CA-12"``; ``None`` tags every recognised jurisdiction.
    """
    if not isinstance(payload, Mapping):
        raise ValueError("payload: must be an object")
    pilots = _parse_pilots(pilot_jurisdictions)
    if "data" in payload:
        record, texts = _from_regulations_gov(payload)
    else:
        record, texts = _from_federal_register(payload)
    record["pilot_tags"] = _pilot_tags(texts, pilots)
    return record


def compute_comment_countdown(
    rule: Mapping[str, Any],
    reference_utc: datetime | str,
    *,
    closing_soon_seconds: int = DEFAULT_CLOSING_SOON_SECONDS,
) -> dict[str, Any]:
    """Count down to a normalised rule's comment deadline from ``reference_utc``.

    Status is ``closed`` once the reference is past the deadline,
    ``closing_soon`` while at most ``closing_soon_seconds`` remain, and
    ``open`` otherwise. ``seconds_remaining`` is negative after closing.
    """
    if isinstance(closing_soon_seconds, bool) or not isinstance(closing_soon_seconds, int):
        raise ValueError("closing_soon_seconds: must be an integer")
    if closing_soon_seconds < 0:
        raise ValueError("closing_soon_seconds: must be non-negative")
    close_value = rule.get("comment_close_utc")
    if close_value is None:
        raise ValueError(f"{rule.get('document_id')}: no comment deadline recorded")
    close = _parse_instant(close_value, "comment_close_utc")
    reference = _parse_instant(reference_utc, "reference_utc").replace(microsecond=0)
    remaining = int((close - reference).total_seconds())
    if remaining < 0:
        status = "closed"
    elif remaining <= closing_soon_seconds:
        status = "closing_soon"
    else:
        status = "open"
    days, rest = divmod(max(remaining, 0), 86_400)
    hours, rest = divmod(rest, 3_600)
    minutes, seconds = divmod(rest, 60)
    return {
        "document_id": rule.get("document_id"),
        "reference_utc": _format_instant(reference),
        "comment_close_utc": _format_instant(close),
        "status": status,
        "seconds_remaining": remaining,
        "countdown": {"days": days, "hours": hours, "minutes": minutes, "seconds": seconds},
    }


def diff_federal_rules(
    before: Mapping[str, Any],
    after: Mapping[str, Any],
    *,
    pilot_jurisdictions: Iterable[str] | None = None,
) -> dict[str, Any]:
    """Report metadata changes between two revisions of the same rule payload."""
    old = normalize_federal_rule(before, pilot_jurisdictions=pilot_jurisdictions)
    new = normalize_federal_rule(after, pilot_jurisdictions=pilot_jurisdictions)
    if (old["source"], old["document_id"]) != (new["source"], new["document_id"]):
        raise ValueError(
            f"cannot diff different documents: {old['source']}:{old['document_id']} "
            f"vs {new['source']}:{new['document_id']}"
        )
    changes = [
        {"field": field, "before": old[field], "after": new[field]}
        for field in _DIFF_FIELDS
        if old[field] != new[field]
    ]
    shift = None
    if old["comment_close_utc"] is not None and new["comment_close_utc"] is not None:
        shift = int(
            (
                _parse_instant(new["comment_close_utc"], "comment_close_utc")
                - _parse_instant(old["comment_close_utc"], "comment_close_utc")
            ).total_seconds()
        )
    return {
        "source": new["source"],
        "document_id": new["document_id"],
        "changed": bool(changes),
        "changes": changes,
        "deadline_shift_seconds": shift,
    }
