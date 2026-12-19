import json
from datetime import datetime, timedelta, timezone

import pytest

from subnet_contracts.sunlight.public_comment_checklist import (
    build_public_comment_checklist,
)

URL = "https://www.regulations.gov/commenton/EPA-HQ-OAR-2026-0001-0001"
ADVOCACY_TERMS = (
    "support",
    "oppose",
    "urge",
    "should",
    "favor",
    "against",
    "reject",
    "approve",
    "recommend",
)


def _build(**overrides):
    kwargs = {
        "docket_id": "EPA-HQ-OAR-2026-0001",
        "submission_url": URL,
        "deadline": "2026-07-15T03:59:00Z",
    }
    kwargs.update(overrides)
    return build_public_comment_checklist(**kwargs)


def test_happy_path_full_checklist():
    result = _build(
        agency_name="  Environmental Protection Agency ",
        accepted_formats=["pdf", ".docx", "PDF", "txt"],
        max_file_size_mb=10,
        max_attachments=20,
        max_characters=5000,
    )

    assert result["docket_id"] == "EPA-HQ-OAR-2026-0001"
    assert result["agency_name"] == "Environmental Protection Agency"
    assert result["submission_url"] == URL
    assert result["deadline"] == {
        "utc": "2026-07-15T03:59:00Z",
        "eastern": "2026-07-14T23:59:00-04:00",
        "eastern_zone": "EDT",
    }
    assert result["format_rules"] == {
        "accepted_formats": ["PDF", "DOCX", "TXT"],
        "max_file_size_mb": 10,
        "max_attachments": 20,
        "max_characters": 5000,
    }
    assert [item["id"] for item in result["items"]] == [
        "docket_id",
        "submission_url",
        "deadline",
        "accepted_formats",
        "max_file_size",
        "max_attachments",
        "max_characters",
        "confirmation",
    ]
    texts = {item["id"]: item["text"] for item in result["items"]}
    assert texts["docket_id"] == (
        "Reference docket ID EPA-HQ-OAR-2026-0001 on the submission to "
        "Environmental Protection Agency."
    )
    assert texts["submission_url"].endswith(URL)
    assert texts["deadline"] == (
        "Ensure the submission is received by 2026-07-15 03:59 UTC "
        "(2026-07-14 23:59 EDT)."
    )
    assert texts["accepted_formats"] == "Use an accepted file format: PDF, DOCX, TXT."
    assert "10 MB" in texts["max_file_size"]
    assert "20 file(s)" in texts["max_attachments"]
    assert "5000 characters" in texts["max_characters"]


def test_minimal_checklist_omits_unset_format_rules():
    result = _build()

    assert result["agency_name"] is None
    assert result["format_rules"] == {
        "accepted_formats": None,
        "max_file_size_mb": None,
        "max_attachments": None,
        "max_characters": None,
    }
    assert [item["id"] for item in result["items"]] == [
        "docket_id",
        "submission_url",
        "deadline",
        "confirmation",
    ]
    assert result["items"][0]["text"] == (
        "Reference docket ID EPA-HQ-OAR-2026-0001 on the submission."
    )


def test_checklist_text_renders_every_item():
    result = _build(accepted_formats=["pdf"])
    lines = result["checklist_text"].split("\n")

    assert lines == [f"[ ] {item['text']}" for item in result["items"]]


def test_output_is_json_compatible_and_deterministic():
    first = _build(accepted_formats=("pdf",), max_characters=100)
    second = _build(accepted_formats=("pdf",), max_characters=100)

    assert first == second
    assert json.loads(json.dumps(first)) == first
    first["items"].clear()
    assert second["items"]


def test_output_contains_no_policy_advocacy():
    result = _build(
        agency_name="Agency",
        accepted_formats=["pdf"],
        max_file_size_mb=1,
        max_attachments=1,
        max_characters=1,
    )
    text = result["checklist_text"].lower()

    for term in ADVOCACY_TERMS:
        assert term not in text


def test_does_not_accept_free_form_commentary():
    with pytest.raises(TypeError):
        _build(comment="I support this rule")


@pytest.mark.parametrize(
    ("deadline", "utc", "eastern", "zone"),
    [
        # Winter: EST.
        ("2026-01-15T04:59:00Z", "2026-01-15T04:59:00Z", "2026-01-14T23:59:00-05:00", "EST"),
        # Offset input is normalized to UTC.
        ("2026-01-14T23:59:00-05:00", "2026-01-15T04:59:00Z", "2026-01-14T23:59:00-05:00", "EST"),
        # Lower-case z suffix.
        ("2026-01-15T04:59:00z", "2026-01-15T04:59:00Z", "2026-01-14T23:59:00-05:00", "EST"),
        # DST begins 2026-03-08 07:00 UTC.
        ("2026-03-08T06:59:59Z", "2026-03-08T06:59:59Z", "2026-03-08T01:59:59-05:00", "EST"),
        ("2026-03-08T07:00:00Z", "2026-03-08T07:00:00Z", "2026-03-08T03:00:00-04:00", "EDT"),
        # DST ends 2026-11-01 06:00 UTC.
        ("2026-11-01T05:59:59Z", "2026-11-01T05:59:59Z", "2026-11-01T01:59:59-04:00", "EDT"),
        ("2026-11-01T06:00:00Z", "2026-11-01T06:00:00Z", "2026-11-01T01:00:00-05:00", "EST"),
        # 2020 transitions: 2020-03-08 and 2020-11-01.
        ("2020-03-08T07:00:00Z", "2020-03-08T07:00:00Z", "2020-03-08T03:00:00-04:00", "EDT"),
        ("2020-11-01T06:00:00Z", "2020-11-01T06:00:00Z", "2020-11-01T01:00:00-05:00", "EST"),
        # Sub-second precision is dropped from rendering.
        ("2026-07-01T12:00:00.123456+00:00", "2026-07-01T12:00:00Z", "2026-07-01T08:00:00-04:00", "EDT"),
    ],
)
def test_deadline_utc_and_eastern(deadline, utc, eastern, zone):
    result = _build(deadline=deadline)

    assert result["deadline"] == {"utc": utc, "eastern": eastern, "eastern_zone": zone}


def test_deadline_accepts_aware_datetime():
    deadline = datetime(2026, 12, 1, 17, 0, tzinfo=timezone(timedelta(hours=1)))
    result = _build(deadline=deadline)

    assert result["deadline"]["utc"] == "2026-12-01T16:00:00Z"
    assert result["deadline"]["eastern"] == "2026-12-01T11:00:00-05:00"


@pytest.mark.parametrize(
    "deadline",
    [
        "2026-07-15T03:59:00",
        datetime(2026, 7, 15, 3, 59),
        "not a date",
        "",
        20260715,
        None,
    ],
)
def test_invalid_deadline_rejected(deadline):
    with pytest.raises(ValueError, match="deadline"):
        _build(deadline=deadline)


@pytest.mark.parametrize(
    "url",
    [
        "http://www.regulations.gov/comment",
        "ftp://example.gov/comment",
        "https://",
        "www.regulations.gov/comment",
        "https://user:hunter2@example.gov/comment",
        "https://example.gov/com ment",
        "   ",
        None,
    ],
)
def test_invalid_submission_url_rejected(url):
    with pytest.raises(ValueError, match="submission_url"):
        _build(submission_url=url)


def test_submission_url_is_trimmed():
    assert _build(submission_url=f"  {URL}\n")["submission_url"] == URL


@pytest.mark.parametrize("docket_id", ["", "   ", None, 42, "EPA\n2026", "x" * 201])
def test_invalid_docket_id_rejected(docket_id):
    with pytest.raises(ValueError, match="docket_id"):
        _build(docket_id=docket_id)


@pytest.mark.parametrize("agency_name", ["", "  ", 7, "Agency\tName", "a" * 201])
def test_invalid_agency_name_rejected(agency_name):
    with pytest.raises(ValueError, match="agency_name"):
        _build(agency_name=agency_name)


@pytest.mark.parametrize(
    "formats",
    ["pdf", b"pdf", 5, [], ["pdf", ""], ["pdf", "."], ["p d f"], ["pdf/x"], [None]],
)
def test_invalid_accepted_formats_rejected(formats):
    with pytest.raises(ValueError, match="accepted_formats"):
        _build(accepted_formats=formats)


@pytest.mark.parametrize(
    "field", ["max_file_size_mb", "max_attachments", "max_characters"]
)
@pytest.mark.parametrize("value", [0, -1, True, 1.5, "10"])
def test_invalid_numeric_rules_rejected(field, value):
    with pytest.raises(ValueError, match=field):
        _build(**{field: value})
