"""Daily closing-soon digest of open public-comment windows.

Three raw record shapes are accepted and may be mixed in one call:

- Federal Register API documents (``document_number``, ``title``,
  ``agencies``, ``docket_ids``, ``comments_close_on`` and optionally
  ``comment_url`` or ``regulations_dot_gov_info.document_id``);
- Regulations.gov API documents (``{"data": {"id": ..., "attributes": {...}}}``
  with ``title``, ``agencyId``, ``docketId``, ``commentEndDate``);
- state rulemaking notices (``jurisdiction`` as a USPS state code,
  ``notice_id``, ``title``, ``agency``, ``comment_deadline`` as an ISO 8601
  timestamp with offset, and ``comment_url``).

A Federal Register close date is a calendar date; comments are accepted until
11:59:59 PM US Eastern Time on that date. Every entry carries the official
comment submission URL when one is known (Regulations.gov ``commenton`` pages
for federal documents, the agency-published HTTPS URL for state notices) and
``None`` otherwise. The clock is always an argument, so digests are
deterministic, and only public-record metadata is reported.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import date, datetime, timedelta, timezone
from typing import Any

__all__ = ["build_closing_soon_digest"]

DEFAULT_WINDOW_HOURS = 72

REGULATIONS_GOV_COMMENT_URL = "https://www.regulations.gov/commenton/{document_id}"

_STATE_CODES = frozenset(
    "AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS "
    "MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI "
    "WY".split()
)


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label}: must be a non-empty string")
    return " ".join(value.split())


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


def _https_url(value: Any, label: str) -> str | None:
    if value is None:
        return None
    url = _text(value, label)
    if not url.lower().startswith("https://") or len(url) <= len("https://"):
        raise ValueError(f"{label}: must be an https:// URL")
    return url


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
        return date.fromisoformat(text[:10] if "T" in text else text)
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


def _from_federal_register(record: Mapping[str, Any]) -> dict[str, Any]:
    close = record.get("comments_close_on")
    url = _https_url(record.get("comment_url"), "comment_url")
    info = record.get("regulations_dot_gov_info")
    if url is None and isinstance(info, Mapping) and info.get("document_id") is not None:
        url = REGULATIONS_GOV_COMMENT_URL.format(
            document_id=_text(info["document_id"], "regulations_dot_gov_info.document_id")
        )
    return {
        "source": "federal_register",
        "jurisdiction": "US",
        "document_id": _text(record.get("document_number"), "document_number"),
        "title": _text(record.get("title"), "title"),
        "agencies": _text_list(record.get("agencies"), "agencies"),
        "docket_ids": _text_list(record.get("docket_ids"), "docket_ids"),
        "close": None
        if close is None
        else _eastern_close_instant(_parse_date(close, "comments_close_on")),
        "comment_url": url,
    }


def _from_regulations_gov(record: Mapping[str, Any]) -> dict[str, Any]:
    data = record["data"]
    if not isinstance(data, Mapping):
        raise ValueError("data: must be an object")
    attributes = data.get("attributes")
    if not isinstance(attributes, Mapping):
        raise ValueError("data.attributes: must be an object")
    document_id = _text(data.get("id"), "data.id")
    close = attributes.get("commentEndDate")
    return {
        "source": "regulations_gov",
        "jurisdiction": "US",
        "document_id": document_id,
        "title": _text(attributes.get("title"), "title"),
        "agencies": _text_list(attributes.get("agencyId"), "agencyId"),
        "docket_ids": _text_list(attributes.get("docketId"), "docketId"),
        "close": None if close is None else _parse_instant(close, "commentEndDate"),
        "comment_url": REGULATIONS_GOV_COMMENT_URL.format(document_id=document_id),
    }


def _from_state_notice(record: Mapping[str, Any]) -> dict[str, Any]:
    jurisdiction = _text(record.get("jurisdiction"), "jurisdiction").upper()
    if jurisdiction not in _STATE_CODES:
        raise ValueError(f"jurisdiction: unknown state code {record.get('jurisdiction')!r}")
    close = record.get("comment_deadline")
    return {
        "source": "state_rulemaking",
        "jurisdiction": jurisdiction,
        "document_id": _text(record.get("notice_id"), "notice_id"),
        "title": _text(record.get("title"), "title"),
        "agencies": _text_list(record.get("agency"), "agency"),
        "docket_ids": _text_list(record.get("docket_id"), "docket_id"),
        "close": None if close is None else _parse_instant(close, "comment_deadline"),
        "comment_url": _https_url(record.get("comment_url"), "comment_url"),
    }


def _normalize(record: Any) -> dict[str, Any]:
    if not isinstance(record, Mapping):
        raise ValueError("record: must be an object")
    if "data" in record:
        return _from_regulations_gov(record)
    if "document_number" in record:
        return _from_federal_register(record)
    if "jurisdiction" in record:
        return _from_state_notice(record)
    raise ValueError("record: not a Federal Register, Regulations.gov or state notice")


def build_closing_soon_digest(
    records: Iterable[Mapping[str, Any]],
    reference_utc: datetime | str,
    *,
    window_hours: int = DEFAULT_WINDOW_HOURS,
) -> dict[str, Any]:
    """Build the digest of comment windows closing within ``window_hours``.

    A window is included while ``0 <= seconds_remaining <= window_hours * 3600``
    at ``reference_utc``. Entries are sorted by time remaining (soonest first),
    then by source and document id. Records whose window has closed, lies
    beyond the horizon, or has no recorded deadline are counted under
    ``excluded``. Identical repeated records collapse to one entry; repeated
    ids with conflicting content raise ``ValueError``.
    """
    if isinstance(window_hours, bool) or not isinstance(window_hours, int):
        raise ValueError("window_hours: must be an integer")
    if window_hours <= 0:
        raise ValueError("window_hours: must be positive")
    if isinstance(records, (str, bytes, Mapping)):
        raise ValueError("records: must be an iterable of record objects")
    reference = _parse_instant(reference_utc, "reference_utc").replace(microsecond=0)
    horizon = window_hours * 3_600

    unique: dict[tuple[str, str], dict[str, Any]] = {}
    for record in records:
        normalized = _normalize(record)
        key = (normalized["source"], normalized["document_id"])
        if key in unique and unique[key] != normalized:
            raise ValueError(f"conflicting records for {key[0]}:{key[1]}")
        unique[key] = normalized

    excluded = {"closed": 0, "beyond_window": 0, "no_deadline": 0}
    entries = []
    for normalized in unique.values():
        close = normalized.pop("close")
        if close is None:
            excluded["no_deadline"] += 1
            continue
        remaining = int((close - reference).total_seconds())
        if remaining < 0:
            excluded["closed"] += 1
        elif remaining > horizon:
            excluded["beyond_window"] += 1
        else:
            normalized["comment_close_utc"] = _format_instant(close)
            normalized["seconds_remaining"] = remaining
            normalized["hours_remaining"] = round(remaining / 3_600, 2)
            entries.append(normalized)
    entries.sort(key=lambda e: (e["seconds_remaining"], e["source"], e["document_id"]))

    by_source = {"federal_register": 0, "regulations_gov": 0, "state_rulemaking": 0}
    for entry in entries:
        by_source[entry["source"]] += 1
    return {
        "digest_date": reference.date().isoformat(),
        "reference_utc": _format_instant(reference),
        "window_hours": window_hours,
        "entry_count": len(entries),
        "by_source": by_source,
        "missing_comment_url": sum(1 for entry in entries if entry["comment_url"] is None),
        "excluded": excluded,
        "entries": entries,
    }
