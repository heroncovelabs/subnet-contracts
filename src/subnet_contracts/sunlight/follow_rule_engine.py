"""Resident follow rules evaluated against daily public-record diffs.

A *follow rule* is a mapping with:

- ``rule_id`` and ``resident_id``: non-empty strings;
- ``kind``: one of ``"place"``, ``"body"``, ``"topic"``, ``"keyword"`` or
  ``"matter"``;
- ``value``: the non-empty string the rule follows.

A *diff record* describes one change to one public matter on one day:

- ``matter_id``: non-empty string identifying the matter;
- ``change``: non-empty string such as ``"added"`` or ``"modified"``;
- ``record_date``: the diff day as ``YYYY-MM-DD`` (or a ``date``);
- optional ``title`` and ``summary`` strings, ``body`` string, and
  ``places`` and ``topics`` lists of strings.

Rules match as follows, always case-insensitively and with whitespace
collapsed:

- ``place``: the value equals one of the record's ``places``;
- ``body``: the value equals the record's ``body``;
- ``topic``: the value equals one of the record's ``topics``;
- ``keyword``: the value appears as whole words in ``title`` or ``summary``;
- ``matter``: the value equals the record's ``matter_id``.

A resident receives at most one notification per ``(matter_id, change,
record_date)``, however many of their rules match it; the event lists every
matching rule. Each event carries a ``dedup_key`` (SHA-256 of resident,
matter, change and day) and keys passed in ``already_sent`` are suppressed,
so re-running a day never re-notifies. Identical repeated rules or records
collapse to one; repeats with conflicting content raise ``ValueError``.
Inputs are never mutated and the output is deterministic.
"""
from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable, Mapping
from datetime import date
from typing import Any

__all__ = ["RULE_KINDS", "dedup_key", "evaluate_follow_rules"]

RULE_KINDS: frozenset[str] = frozenset({"place", "body", "topic", "keyword", "matter"})


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label}: must be a non-empty string")
    return " ".join(value.split())


def _optional_text(value: Any, label: str) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError(f"{label}: must be a string")
    return " ".join(value.split())


def _text_list(value: Any, label: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, (str, bytes, Mapping)) or not isinstance(value, Iterable):
        raise ValueError(f"{label}: must be a list of strings")
    return tuple(sorted({_text(entry, label) for entry in value}))


def _record_date(value: Any) -> str:
    if isinstance(value, date):
        return value.isoformat()
    text = _text(value, "record_date")
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        raise ValueError("record_date: must be a YYYY-MM-DD date") from None


def _iterable(value: Any, label: str) -> Iterable[Any]:
    if isinstance(value, (str, bytes, Mapping)) or not isinstance(value, Iterable):
        raise ValueError(f"{label}: must be an iterable of objects")
    return value


def _normalize_rule(rule: Any) -> dict[str, str]:
    if not isinstance(rule, Mapping):
        raise ValueError("rule: must be an object")
    kind = _text(rule.get("kind"), "kind").lower()
    if kind not in RULE_KINDS:
        raise ValueError(f"kind: must be one of {sorted(RULE_KINDS)}, got {rule.get('kind')!r}")
    return {
        "rule_id": _text(rule.get("rule_id"), "rule_id"),
        "resident_id": _text(rule.get("resident_id"), "resident_id"),
        "kind": kind,
        "value": _text(rule.get("value"), "value"),
    }


def _normalize_record(record: Any) -> dict[str, Any]:
    if not isinstance(record, Mapping):
        raise ValueError("record: must be an object")
    return {
        "matter_id": _text(record.get("matter_id"), "matter_id"),
        "change": _text(record.get("change"), "change").lower(),
        "record_date": _record_date(record.get("record_date")),
        "title": _optional_text(record.get("title"), "title"),
        "summary": _optional_text(record.get("summary"), "summary"),
        "body": _optional_text(record.get("body"), "body"),
        "places": _text_list(record.get("places"), "places"),
        "topics": _text_list(record.get("topics"), "topics"),
    }


def _unique(items: Iterable[dict[str, Any]], key_fields: tuple[str, ...]) -> list[dict[str, Any]]:
    unique: dict[tuple[str, ...], dict[str, Any]] = {}
    for item in items:
        key = tuple(item[field] for field in key_fields)
        if key in unique and unique[key] != item:
            raise ValueError(f"conflicting entries for {':'.join(key)}")
        unique[key] = item
    return list(unique.values())


def _fold(value: str) -> str:
    return value.casefold()


def _keyword_found(keyword: str, text: str) -> bool:
    words = r"\s+".join(re.escape(word) for word in _fold(keyword).split())
    return re.search(rf"(?<!\w){words}(?!\w)", _fold(text)) is not None


def _matches(rule: Mapping[str, str], record: Mapping[str, Any]) -> bool:
    kind, value = rule["kind"], _fold(rule["value"])
    if kind == "place":
        return value in {_fold(place) for place in record["places"]}
    if kind == "body":
        return value == _fold(record["body"])
    if kind == "topic":
        return value in {_fold(topic) for topic in record["topics"]}
    if kind == "keyword":
        return any(_keyword_found(rule["value"], record[field]) for field in ("title", "summary"))
    return value == _fold(record["matter_id"])


def dedup_key(resident_id: str, matter_id: str, change: str, record_date: str) -> str:
    """Return the stable notification key for one resident and one change."""
    material = "\x1f".join((resident_id, matter_id, change, record_date))
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def evaluate_follow_rules(
    rules: Iterable[Mapping[str, Any]],
    records: Iterable[Mapping[str, Any]],
    *,
    already_sent: Iterable[str] = (),
) -> list[dict[str, Any]]:
    """Return deduplicated notification events for rules matching records.

    Each event has ``dedup_key``, ``resident_id``, ``matter_id``, ``change``,
    ``record_date``, ``title``, ``matched_rule_ids`` and ``matched_kinds``
    (both sorted). Events are sorted by resident, day, matter and change.
    """
    unique_rules = _unique(
        (_normalize_rule(rule) for rule in _iterable(rules, "rules")), ("rule_id",)
    )
    unique_records = _unique(
        (_normalize_record(record) for record in _iterable(records, "records")),
        ("matter_id", "change", "record_date"),
    )
    if isinstance(already_sent, (str, bytes)):
        raise ValueError("already_sent: must be an iterable of dedup keys")
    sent = set(already_sent)

    events: dict[str, dict[str, Any]] = {}
    for record in unique_records:
        for rule in unique_rules:
            if not _matches(rule, record):
                continue
            key = dedup_key(
                rule["resident_id"], record["matter_id"], record["change"], record["record_date"]
            )
            if key in sent:
                continue
            event = events.setdefault(
                key,
                {
                    "dedup_key": key,
                    "resident_id": rule["resident_id"],
                    "matter_id": record["matter_id"],
                    "change": record["change"],
                    "record_date": record["record_date"],
                    "title": record["title"],
                    "matched_rule_ids": set(),
                    "matched_kinds": set(),
                },
            )
            event["matched_rule_ids"].add(rule["rule_id"])
            event["matched_kinds"].add(rule["kind"])

    result = []
    for event in events.values():
        event["matched_rule_ids"] = sorted(event["matched_rule_ids"])
        event["matched_kinds"] = sorted(event["matched_kinds"])
        result.append(event)
    result.sort(
        key=lambda e: (e["resident_id"], e["record_date"], e["matter_id"], e["change"])
    )
    return result
