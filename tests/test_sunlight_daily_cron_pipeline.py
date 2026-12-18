import hashlib
import json
import xml.etree.ElementTree as ET

import pytest

from subnet_contracts.sunlight.daily_cron_pipeline import (
    DailyBuild,
    build_daily_site,
    diff_snapshots,
    write_daily_site,
)

SITE = {"site_title": "Springfield records", "site_url": "https://sunlight.example.org/"}


def _record(record_id="ORD-1", **fields):
    return {
        "jurisdiction": "Springfield",
        "record_type": "ordinance",
        "record_id": record_id,
        "source_url": f"https://records.example.org/{record_id}",
        "fields": fields,
    }


def _previous():
    return {
        "captured_at": "2026-12-17T06:00:00Z",
        "records": [
            _record("ORD-1", status="introduced", votes_for=3),
            _record("ORD-2", status="adopted"),
        ],
    }


def _current():
    return {
        "captured_at": "2026-12-18T06:00:00+00:00",
        "records": [
            _record("ORD-3", status="introduced", scheduled_at="2027-01-05T19:00:00-05:00"),
            _record("ORD-1", status="adopted", votes_for=5, vote_date="2026-12-17"),
        ],
    }


# Diff


def test_diff_reports_added_removed_and_modified_fields_in_order():
    changes = diff_snapshots(_previous(), _current())
    summary = [(c["record_id"], c["kind"], c["field"], c["before"], c["after"]) for c in changes]
    assert summary == [
        ("ORD-1", "modified", "status", "introduced", "adopted"),
        ("ORD-1", "modified", "vote_date", None, "2026-12-17"),
        ("ORD-1", "modified", "votes_for", 3, 5),
        ("ORD-2", "removed", None, {"status": "adopted"}, None),
        (
            "ORD-3",
            "added",
            None,
            None,
            {"scheduled_at": "2027-01-05T19:00:00-05:00", "status": "introduced"},
        ),
    ]
    assert changes[3]["source_url"] == "https://records.example.org/ORD-2"
    assert all(c["change_id"].startswith("sha256:") for c in changes)
    assert len({c["change_id"] for c in changes}) == len(changes)


def test_first_run_marks_every_record_added():
    changes = diff_snapshots(None, _current())
    assert [(c["record_id"], c["kind"]) for c in changes] == [
        ("ORD-1", "added"),
        ("ORD-3", "added"),
    ]


def test_identical_snapshots_have_no_changes():
    snapshot = _previous()
    assert diff_snapshots(snapshot, snapshot) == ()


def test_value_types_are_compared_strictly():
    before = {"captured_at": "2026-12-17T00:00:00Z", "records": [_record(a=1, b=1, c=1.0)]}
    after = {"captured_at": "2026-12-18T00:00:00Z", "records": [_record(a=True, b=1.0, c=1.0)]}
    assert [c["field"] for c in diff_snapshots(before, after)] == ["a", "b"]


def test_source_url_changes_are_not_field_changes():
    moved = _previous()
    moved["records"][0]["source_url"] = "https://records.example.org/moved"
    assert diff_snapshots(_previous(), moved) == ()


# Pipeline outputs


def test_build_produces_files_and_manifest():
    build = build_daily_site(_previous(), _current(), **SITE)
    assert isinstance(build, DailyBuild)
    assert build.run_date == "2026-12-18"
    assert list(build.files) == ["calendar.ics", "feed.xml", "index.html", "manifest.json"]
    manifest = json.loads(build.files["manifest.json"])
    assert manifest == build.manifest
    assert manifest["previous_captured_at"] == "2026-12-17T06:00:00Z"
    assert manifest["current_captured_at"] == "2026-12-18T06:00:00Z"
    assert manifest["counts"] == {
        "added": 1,
        "removed": 1,
        "modified": 3,
        "records": 2,
        "calendar_events": 1,
    }
    listed = {entry["path"]: entry for entry in manifest["files"]}
    assert set(listed) == {"calendar.ics", "feed.xml", "index.html"}
    for path, entry in listed.items():
        data = build.files[path]
        assert entry["bytes"] == len(data)
        assert entry["sha256"] == hashlib.sha256(data).hexdigest()
    assert listed["feed.xml"]["media_type"].startswith("application/rss+xml")


def test_build_is_byte_identical_across_runs():
    first = build_daily_site(_previous(), _current(), **SITE)
    current = _current()
    current["records"].reverse()
    second = build_daily_site(_previous(), current, **SITE)
    assert first.files == second.files


def test_html_is_self_contained_and_escaped():
    current = _current()
    current["records"].append(_record("<b>X&Y</b>", note="<script>alert(1)</script>"))
    page = build_daily_site(_previous(), current, **SITE).files["index.html"].decode()
    assert page.startswith("<!DOCTYPE html>")
    assert "<script" not in page
    assert "&lt;b&gt;X&amp;Y&lt;/b&gt;" in page
    assert "Snapshots 2026-12-17T06:00:00Z to 2026-12-18T06:00:00Z; 6 changes." in page
    assert 'href="https://records.example.org/ORD-2"' in page


def test_rss_feed_is_well_formed():
    build = build_daily_site(_previous(), _current(), **SITE)
    channel = ET.fromstring(build.files["feed.xml"]).find("channel")
    assert channel.findtext("link") == "https://sunlight.example.org/"
    assert channel.findtext("lastBuildDate") == "Fri, 18 Dec 2026 06:00:00 GMT"
    items = channel.findall("item")
    assert [item.findtext("guid") for item in items] == [c["change_id"] for c in build.changes]
    assert items[0].findtext("title") == "Springfield ordinance ORD-1: modified status"
    assert items[0].findtext("description") == "before: introduced\nafter: adopted"
    assert items[3].findtext("category") == "removed"


def test_ics_calendar_lists_scheduled_records():
    build = build_daily_site(_previous(), _current(), **SITE)
    text = build.files["calendar.ics"].decode()
    lines = text.replace("\r\n ", "").split("\r\n")
    assert lines[0] == "BEGIN:VCALENDAR"
    assert lines[-2:] == ["END:VCALENDAR", ""]
    assert text.count("BEGIN:VEVENT") == 1
    assert "DTSTART:20270106T000000Z" in lines
    assert "DTSTAMP:20261218T060000Z" in lines
    assert "SUMMARY:Springfield ordinance ORD-3" in lines
    assert "URL:https://records.example.org/ORD-3" in lines
    assert any(line.startswith("UID:") and line.endswith("@sunlight.example.org") for line in lines)


def test_ics_escapes_and_folds_long_lines():
    record = _record("A,B;" + "é" * 80, scheduled_at="2027-02-01T10:00:00Z")
    current = {"captured_at": "2026-12-18T00:00:00Z", "records": [record]}
    text = build_daily_site(None, current, **SITE).files["calendar.ics"].decode()
    assert "A\\,B\\;" in text
    for line in text.split("\r\n"):
        assert len(line.encode("utf-8")) <= 75


def test_empty_snapshots_produce_empty_outputs():
    empty_prev = {"captured_at": "2026-12-17T00:00:00Z", "records": []}
    empty_curr = {"captured_at": "2026-12-18T00:00:00Z", "records": []}
    build = build_daily_site(empty_prev, empty_curr, **SITE)
    assert build.changes == ()
    assert "<p>0 changes.</p>" in build.files["index.html"].decode()
    assert ET.fromstring(build.files["feed.xml"]).find("channel").findall("item") == []
    assert "VEVENT" not in build.files["calendar.ics"].decode()
    assert build.manifest["counts"]["records"] == 0


def test_first_run_manifest_has_no_previous_snapshot():
    build = build_daily_site(None, _current(), **SITE)
    assert build.manifest["previous_captured_at"] is None
    assert build.manifest["counts"]["added"] == 2
    assert "Snapshot 2026-12-18T06:00:00Z; 2 changes." in build.files["index.html"].decode()


def test_write_daily_site_writes_all_files(tmp_path):
    build = build_daily_site(_previous(), _current(), **SITE)
    written = write_daily_site(build, tmp_path / "site")
    assert [path.name for path in written] == list(build.files)
    for path in written:
        assert path.read_bytes() == build.files[path.name]


# Validation


@pytest.mark.parametrize(
    "mutate, error",
    [
        (lambda s: s.update(captured_at="2026-12-18T06:00:00"), ValueError),
        (lambda s: s.update(captured_at="yesterday"), ValueError),
        (lambda s: s.update(records="ORD-1"), TypeError),
        (lambda s: s["records"].append(s["records"][0]), ValueError),
        (lambda s: s["records"][0].update(record_id=" "), ValueError),
        (lambda s: s["records"][0].update(jurisdiction=None), TypeError),
        (lambda s: s["records"][0].update(source_url="ftp://example.org/x"), ValueError),
        (lambda s: s["records"][0].update(fields=[1]), TypeError),
        (lambda s: s["records"][0]["fields"].update(total=float("nan")), ValueError),
        (lambda s: s["records"][0]["fields"].update(items=[1, 2]), TypeError),
        (lambda s: s["records"][0]["fields"].update(scheduled_at="soon"), ValueError),
        (lambda s: s["records"].append("ORD-9"), TypeError),
    ],
)
def test_invalid_snapshots_are_rejected(mutate, error):
    current = _current()
    mutate(current)
    with pytest.raises(error):
        build_daily_site(_previous(), current, **SITE)


def test_current_snapshot_must_be_newer():
    current = _current()
    current["captured_at"] = "2026-12-17T06:00:00Z"
    with pytest.raises(ValueError, match="later"):
        build_daily_site(_previous(), current, **SITE)


@pytest.mark.parametrize(
    "overrides",
    [{"site_title": ""}, {"site_url": "not a url"}, {"site_url": "javascript:alert(1)"}],
)
def test_invalid_site_settings_are_rejected(overrides):
    with pytest.raises(ValueError):
        build_daily_site(_previous(), _current(), **{**SITE, **overrides})
