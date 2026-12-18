"""Deterministic tests for neutral agenda change explanations."""

import copy
import json
from datetime import datetime, timezone

import pytest

from subnet_contracts.sunlight.diff_explainer import CHANGE_TYPES, explain_agenda_change

OLD_SHA = "a" * 64
NEW_SHA = "0123456789abcdef" * 4
START = "2026-03-10T18:00:00Z"

# Words that would signal speculation, motive attribution or partisan framing.
LOADED_WORDS = (
    "secret", "quietly", "sneak", "suspicious", "hidden", "controversial",
    "likely", "probably", "possibly", "perhaps", "might", "may ", "because",
    "intend", "attempt", "violat", "illegal", "democrat", "republican",
    "liberal", "conservative", "scandal", "!",
)


def _assert_neutral(summary):
    lowered = summary.lower()
    for word in LOADED_WORDS:
        assert word not in lowered, word


# --- additions and removals ---------------------------------------------


def test_added_item_with_title_and_meeting():
    result = explain_agenda_change(
        {"change_type": "added", "item_id": "2026-014", "title": "Approve paving contract", "meeting_id": "cc-2026-03-10"}
    )
    assert result == {
        "change_type": "added",
        "item_id": "2026-014",
        "meeting_id": "cc-2026-03-10",
        "summary": 'Agenda item 2026-014 ("Approve paving contract") was added to the agenda for meeting cc-2026-03-10.',
        "facts": {"title": "Approve paving contract"},
    }


def test_removed_item_without_title_or_meeting():
    result = explain_agenda_change({"change_type": "removed", "item_id": 7})
    assert result["item_id"] == "7"
    assert result["meeting_id"] is None
    assert result["summary"] == "Agenda item 7 was removed from the agenda."
    assert result["facts"] == {"title": None}


def test_title_whitespace_is_collapsed_and_blank_title_is_omitted():
    collapsed = explain_agenda_change({"change_type": "added", "item_id": "A1", "title": "  Budget \n  hearing "})
    assert collapsed["summary"] == 'Agenda item A1 ("Budget hearing") was added to the agenda.'
    blank = explain_agenda_change({"change_type": "added", "item_id": "A1", "title": "   "})
    assert blank["summary"] == "Agenda item A1 was added to the agenda."


def test_item_id_is_stripped():
    result = explain_agenda_change({"change_type": "removed", "item_id": "  B-2 "})
    assert result["item_id"] == "B-2"


# --- exhibit replacements -----------------------------------------------


def test_exhibit_replacement_reports_both_digests():
    result = explain_agenda_change(
        {
            "change_type": "exhibit_replaced",
            "item_id": "2026-014",
            "meeting_id": "cc-2026-03-10",
            "exhibit_name": "Exhibit A - staff report.pdf",
            "previous_sha256": OLD_SHA,
            "current_sha256": NEW_SHA,
        }
    )
    assert result == {
        "change_type": "exhibit_replaced",
        "item_id": "2026-014",
        "meeting_id": "cc-2026-03-10",
        "summary": (
            'The exhibit "Exhibit A - staff report.pdf" on agenda item 2026-014 for meeting cc-2026-03-10 '
            "was replaced with a file of different content. "
            f"Previous SHA-256: {OLD_SHA}. Current SHA-256: {NEW_SHA}."
        ),
        "facts": {
            "exhibit_name": "Exhibit A - staff report.pdf",
            "previous_sha256": OLD_SHA,
            "current_sha256": NEW_SHA,
        },
    }


def test_exhibit_digests_are_normalized_to_lowercase():
    result = explain_agenda_change(
        {
            "change_type": "exhibit_replaced",
            "item_id": "1",
            "exhibit_name": "map.pdf",
            "previous_sha256": " " + OLD_SHA.upper() + " ",
            "current_sha256": NEW_SHA.upper(),
        }
    )
    assert result["facts"]["previous_sha256"] == OLD_SHA
    assert result["facts"]["current_sha256"] == NEW_SHA


def test_identical_digests_are_rejected_case_insensitively():
    with pytest.raises(ValueError, match="identical"):
        explain_agenda_change(
            {
                "change_type": "exhibit_replaced",
                "item_id": "1",
                "exhibit_name": "map.pdf",
                "previous_sha256": NEW_SHA,
                "current_sha256": NEW_SHA.upper(),
            }
        )


@pytest.mark.parametrize("digest", ["abc", "g" * 64, "a" * 63, "a" * 65, ""])
def test_malformed_digest_is_rejected(digest):
    with pytest.raises(ValueError, match="SHA-256"):
        explain_agenda_change(
            {
                "change_type": "exhibit_replaced",
                "item_id": "1",
                "exhibit_name": "map.pdf",
                "previous_sha256": OLD_SHA,
                "current_sha256": digest,
            }
        )


def test_non_string_digest_is_rejected():
    with pytest.raises(TypeError, match="current_sha256"):
        explain_agenda_change(
            {
                "change_type": "exhibit_replaced",
                "item_id": "1",
                "exhibit_name": "map.pdf",
                "previous_sha256": OLD_SHA,
                "current_sha256": b"a" * 64,
            }
        )


def test_exhibit_name_is_required():
    with pytest.raises(ValueError, match="exhibit_name"):
        explain_agenda_change(
            {"change_type": "exhibit_replaced", "item_id": "1", "previous_sha256": OLD_SHA, "current_sha256": NEW_SHA}
        )


# --- notice lead time ---------------------------------------------------


def _notice(published_at, **extra):
    record = {"change_type": "notice_lead_time", "published_at": published_at, "meeting_start": START}
    record.update(extra)
    return explain_agenda_change(record)


def test_notice_met():
    result = _notice("2026-03-08T12:00:00Z", meeting_id="m-1")
    assert result["summary"] == (
        "The agenda for meeting m-1 was published at 2026-03-08T12:00:00Z, 54 hours before "
        "the scheduled meeting start at 2026-03-10T18:00:00Z. "
        "The minimum notice period is 24 hours; the recorded lead time meets it."
    )
    assert result["item_id"] is None
    assert result["facts"] == {
        "published_at": "2026-03-08T12:00:00Z",
        "meeting_start": START,
        "minimum_hours": 24,
        "lead_time_hours": 54.0,
        "shortfall_hours": 0.0,
        "status": "met",
    }


def test_notice_exactly_at_minimum_is_met():
    result = _notice("2026-03-08T18:00:00Z", minimum_hours=48)
    assert result["facts"]["status"] == "met"
    assert "48 hours before" in result["summary"]
    assert "The minimum notice period is 48 hours; the recorded lead time meets it." in result["summary"]


def test_notice_late_reports_shortfall():
    result = _notice("2026-03-09T23:30:00Z", minimum_hours=24)
    assert result["facts"]["status"] == "late"
    assert result["summary"] == (
        "The agenda was published at 2026-03-09T23:30:00Z, 18 hours 30 minutes before "
        "the scheduled meeting start at 2026-03-10T18:00:00Z. "
        "The minimum notice period is 24 hours; the recorded lead time is 5 hours 30 minutes shorter than the minimum."
    )


def test_notice_shortfall_under_one_minute_is_not_rounded_to_met():
    result = _notice("2026-03-09T18:00:01Z")
    assert result["facts"]["status"] == "late"
    assert "23 hours 59 minutes before" in result["summary"]
    assert "less than 1 minute shorter than the minimum" in result["summary"]


def test_notice_post_hoc():
    result = _notice("2026-03-10T19:01:00Z")
    assert result["facts"]["status"] == "post_hoc"
    assert result["summary"] == (
        "The agenda was published at 2026-03-10T19:01:00Z, 1 hour 1 minute after "
        "the scheduled meeting start at 2026-03-10T18:00:00Z. "
        "The minimum notice period is 24 hours; the agenda was not published before the meeting start."
    )


def test_notice_accepts_offsets_and_datetimes():
    published = datetime(2026, 3, 9, 13, 0, tzinfo=timezone.utc)
    result = explain_agenda_change(
        {"change_type": "notice_lead_time", "published_at": published, "meeting_start": "2026-03-10T13:00:00-05:00"}
    )
    assert result["facts"]["meeting_start"] == START
    assert "29 hours before" in result["summary"]


def test_notice_fractional_minimum():
    result = _notice("2026-03-10T06:00:00Z", minimum_hours=12.5)
    assert result["facts"]["status"] == "late"
    assert "The minimum notice period is 12 hours 30 minutes" in result["summary"]
    assert "30 minutes shorter than the minimum" in result["summary"]


def test_notice_rejects_naive_timestamp():
    with pytest.raises(ValueError, match="timezone"):
        _notice("2026-03-08T12:00:00")


def test_notice_requires_meeting_start():
    with pytest.raises(ValueError, match="meeting_start"):
        explain_agenda_change({"change_type": "notice_lead_time", "published_at": START})


# --- validation, neutrality and determinism -----------------------------


def test_change_types_are_exported():
    assert CHANGE_TYPES == ("added", "removed", "exhibit_replaced", "notice_lead_time")


@pytest.mark.parametrize("change_type", [None, "modified", "ADDED", ["added"]])
def test_unknown_change_type_is_rejected(change_type):
    with pytest.raises(ValueError, match="change_type"):
        explain_agenda_change({"change_type": change_type, "item_id": "1"})


@pytest.mark.parametrize("value", [None, "added", ["added"], 3])
def test_non_mapping_is_rejected(value):
    with pytest.raises(TypeError, match="mapping"):
        explain_agenda_change(value)


@pytest.mark.parametrize("change_type", ["added", "removed", "exhibit_replaced"])
def test_item_id_is_required(change_type):
    with pytest.raises(ValueError, match="item_id"):
        explain_agenda_change({"change_type": change_type})


@pytest.mark.parametrize("item_id, error", [("   ", ValueError), (True, TypeError), (1.5, TypeError)])
def test_invalid_item_id_is_rejected(item_id, error):
    with pytest.raises(error, match="item_id"):
        explain_agenda_change({"change_type": "added", "item_id": item_id})


def test_non_string_title_is_rejected():
    with pytest.raises(TypeError, match="title"):
        explain_agenda_change({"change_type": "added", "item_id": "1", "title": 42})


ALL_RECORDS = [
    {"change_type": "added", "item_id": "1", "title": "Zoning variance", "meeting_id": "m"},
    {"change_type": "removed", "item_id": "2", "title": "Police budget amendment"},
    {
        "change_type": "exhibit_replaced",
        "item_id": "3",
        "exhibit_name": "contract.pdf",
        "previous_sha256": OLD_SHA,
        "current_sha256": NEW_SHA,
    },
    {"change_type": "notice_lead_time", "published_at": "2026-03-08T12:00:00Z", "meeting_start": START},
    {"change_type": "notice_lead_time", "published_at": "2026-03-10T12:00:00Z", "meeting_start": START},
    {"change_type": "notice_lead_time", "published_at": "2026-03-11T12:00:00Z", "meeting_start": START},
]


@pytest.mark.parametrize("record", ALL_RECORDS, ids=lambda record: record["change_type"])
def test_summaries_are_neutral_deterministic_and_json_compatible(record):
    original = copy.deepcopy(record)
    first = explain_agenda_change(record)
    second = explain_agenda_change(copy.deepcopy(record))
    assert first == second
    assert record == original
    assert json.loads(json.dumps(first)) == first
    _assert_neutral(first["summary"])
    assert first["summary"].endswith(".")
