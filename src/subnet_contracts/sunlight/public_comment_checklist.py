"""Neutral procedural checklists for public comment submissions.

:func:`build_public_comment_checklist` turns the procedural facts of a public
comment period -- docket identifier, official submission URL, deadline and
format rules -- into a fixed, ordered checklist.  The checklist describes only
*how* to submit a comment; it never suggests what a comment should say, and
the function accepts no free-form commentary that could carry policy
advocacy.

The deadline is reported in UTC and in US Eastern time.  Eastern time is
computed with the US daylight-saving rules in effect since 2007 (second
Sunday in March through first Sunday in November), so no time zone database
is required.

The module is deterministic and uses only the Python standard library.  No
clock, network access, or randomness is consulted, and every call returns
fresh JSON-compatible data.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Iterable
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlsplit

__all__ = ["build_public_comment_checklist"]

_MAX_DOCKET_CHARS = 200
_MAX_AGENCY_NAME_CHARS = 200
_MAX_URL_CHARS = 2_000
_MAX_FORMAT_CHARS = 20

_EST = timezone(timedelta(hours=-5), "EST")
_EDT = timezone(timedelta(hours=-4), "EDT")


def _text(value: Any, label: str, *, max_chars: int) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{label}: must be a string")
    text = value.strip()
    if not text:
        raise ValueError(f"{label}: must not be blank")
    if any(unicodedata.category(char) == "Cc" for char in text):
        raise ValueError(f"{label}: must not contain control characters")
    if len(text) > max_chars:
        raise ValueError(f"{label}: must be at most {max_chars} characters")
    return text


def _submission_url(value: Any) -> str:
    url = _text(value, "submission_url", max_chars=_MAX_URL_CHARS)
    if any(char.isspace() for char in url):
        raise ValueError("submission_url: must not contain whitespace")
    parts = urlsplit(url)
    if parts.scheme.lower() != "https":
        raise ValueError("submission_url: must use https")
    if not parts.hostname:
        raise ValueError("submission_url: must include a host")
    if parts.username is not None or parts.password is not None:
        raise ValueError("submission_url: must not embed credentials")
    return url


def _deadline(value: Any) -> datetime:
    if isinstance(value, str):
        text = value.strip()
        if text.endswith(("Z", "z")):
            text = text[:-1] + "+00:00"
        try:
            value = datetime.fromisoformat(text)
        except ValueError:
            raise ValueError(
                f"deadline: not an ISO 8601 timestamp: {value!r}"
            ) from None
    if not isinstance(value, datetime):
        raise ValueError(
            f"deadline: must be a datetime or ISO 8601 string, "
            f"got {type(value).__name__}"
        )
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("deadline: must include a UTC offset")
    return value.astimezone(timezone.utc)


def _nth_sunday_utc(year: int, month: int, nth: int, utc_hour: int) -> datetime:
    first = datetime(year, month, 1, tzinfo=timezone.utc)
    offset = (6 - first.weekday()) % 7
    return first + timedelta(days=offset + 7 * (nth - 1), hours=utc_hour)


def _to_eastern(moment: datetime) -> datetime:
    # DST starts at 02:00 EST (07:00 UTC) on the second Sunday in March and
    # ends at 02:00 EDT (06:00 UTC) on the first Sunday in November.
    dst_start = _nth_sunday_utc(moment.year, 3, 2, 7)
    dst_end = _nth_sunday_utc(moment.year, 11, 1, 6)
    zone = _EDT if dst_start <= moment < dst_end else _EST
    return moment.astimezone(zone)


def _formats(value: Any) -> list[str] | None:
    if value is None:
        return None
    if isinstance(value, (str, bytes)) or not isinstance(value, Iterable):
        raise ValueError("accepted_formats: must be an iterable of strings")
    formats: list[str] = []
    for index, item in enumerate(value):
        label = f"accepted_formats[{index}]"
        name = _text(item, label, max_chars=_MAX_FORMAT_CHARS)
        name = name.lstrip(".").upper()
        if not name or not name.isalnum():
            raise ValueError(f"{label}: must be a file extension such as PDF")
        if name not in formats:
            formats.append(name)
    if not formats:
        raise ValueError("accepted_formats: must not be empty")
    return formats


def _positive_int(value: Any, label: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{label}: must be an integer")
    if value <= 0:
        raise ValueError(f"{label}: must be positive")
    return value


def _iso(moment: datetime) -> str:
    return moment.isoformat(timespec="seconds")


def _items(
    docket_id: str,
    agency: str | None,
    url: str,
    deadline_utc: datetime,
    deadline_et: datetime,
    formats: list[str] | None,
    max_file_size_mb: int | None,
    max_attachments: int | None,
    max_characters: int | None,
) -> list[dict[str, str]]:
    docket_text = f"Reference docket ID {docket_id} on the submission"
    if agency is not None:
        docket_text = f"{docket_text} to {agency}"
    utc_label = deadline_utc.strftime("%Y-%m-%d %H:%M UTC")
    et_label = deadline_et.strftime("%Y-%m-%d %H:%M ") + deadline_et.tzname()
    items = [
        ("docket_id", f"{docket_text}."),
        ("submission_url", f"Submit through the official channel: {url}"),
        (
            "deadline",
            f"Ensure the submission is received by {utc_label} "
            f"({et_label}).",
        ),
    ]
    if formats is not None:
        listed = ", ".join(formats)
        items.append(
            ("accepted_formats", f"Use an accepted file format: {listed}.")
        )
    if max_file_size_mb is not None:
        items.append(
            ("max_file_size", f"Keep each file at or under {max_file_size_mb} MB.")
        )
    if max_attachments is not None:
        items.append(
            ("max_attachments", f"Attach no more than {max_attachments} file(s).")
        )
    if max_characters is not None:
        items.append(
            (
                "max_characters",
                f"Keep the comment text at or under {max_characters} characters.",
            )
        )
    items.append(
        (
            "confirmation",
            "Save the confirmation or tracking number issued after submission.",
        )
    )
    return [{"id": item_id, "text": text} for item_id, text in items]


def build_public_comment_checklist(
    *,
    docket_id: str,
    submission_url: str,
    deadline: datetime | str,
    agency_name: str | None = None,
    accepted_formats: Iterable[str] | None = None,
    max_file_size_mb: int | None = None,
    max_attachments: int | None = None,
    max_characters: int | None = None,
) -> dict[str, Any]:
    """Build a neutral procedural checklist for a public comment submission.

    ``docket_id`` and ``agency_name`` are trimmed single-line strings.
    ``submission_url`` must be an ``https`` URL with a host and without
    embedded credentials.  ``deadline`` is a timezone-aware
    :class:`~datetime.datetime` or an ISO 8601 string with a UTC offset (a
    trailing ``Z`` is accepted); naive values raise :class:`ValueError`.

    ``accepted_formats`` is an iterable of file extensions, normalized to
    upper case without a leading dot and de-duplicated in first-seen order.
    ``max_file_size_mb``, ``max_attachments`` and ``max_characters`` are
    positive integers.  Omitted format rules produce no checklist item.

    The returned dict contains ``docket_id``, ``agency_name``,
    ``submission_url``, ``deadline`` (``utc``, ``eastern`` and
    ``eastern_zone``), ``format_rules``, the ordered ``items`` list of
    ``{"id", "text"}`` entries and ``checklist_text``, a plain-text rendering
    of the items.
    """
    docket = _text(docket_id, "docket_id", max_chars=_MAX_DOCKET_CHARS)
    agency = (
        None
        if agency_name is None
        else _text(agency_name, "agency_name", max_chars=_MAX_AGENCY_NAME_CHARS)
    )
    url = _submission_url(submission_url)
    deadline_utc = _deadline(deadline)
    deadline_et = _to_eastern(deadline_utc)
    formats = _formats(accepted_formats)
    file_size = _positive_int(max_file_size_mb, "max_file_size_mb")
    attachments = _positive_int(max_attachments, "max_attachments")
    characters = _positive_int(max_characters, "max_characters")

    items = _items(
        docket,
        agency,
        url,
        deadline_utc,
        deadline_et,
        formats,
        file_size,
        attachments,
        characters,
    )
    return {
        "docket_id": docket,
        "agency_name": agency,
        "submission_url": url,
        "deadline": {
            "utc": _iso(deadline_utc).replace("+00:00", "Z"),
            "eastern": _iso(deadline_et),
            "eastern_zone": deadline_et.tzname(),
        },
        "format_rules": {
            "accepted_formats": formats,
            "max_file_size_mb": file_size,
            "max_attachments": attachments,
            "max_characters": characters,
        },
        "items": items,
        "checklist_text": "\n".join(f"[ ] {item['text']}" for item in items),
    }
