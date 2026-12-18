import hashlib
import json
import socket
import xml.etree.ElementTree as ET
from html.parser import HTMLParser

import pytest

from subnet_contracts.accessibility_index import DIMENSIONS
from subnet_contracts.sunlight.e2e_demo_runner import (
    AGENDA_URL,
    ARTIFACT_NAMES,
    GENERATED_AT,
    run_sunlight_demo,
)

ATOM = "{http://www.w3.org/2005/Atom}"


class _LinkCollector(HTMLParser):
    def __init__(self):
        super().__init__()
        self.hrefs = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.hrefs.append(dict(attrs)["href"])


@pytest.fixture(scope="module")
def result():
    return run_sunlight_demo()


def test_result_is_json_compatible_and_has_every_stage(result):
    assert json.loads(json.dumps(result, allow_nan=False)) == result
    for key in (
        "snapshots",
        "snapshot_comparison",
        "agenda_diff",
        "ruleclock",
        "contract_trail",
        "accessibility_index",
        "civic_events",
        "artifacts",
    ):
        assert key in result
    assert result["generated_at"] == GENERATED_AT
    assert result["jurisdiction_id"] == "ny-town-tuxedo"
    assert result["out_dir"] is None
    assert result["written"] == []
    assert sorted(result["artifacts"]) == sorted(ARTIFACT_NAMES)


def test_run_is_deterministic():
    assert run_sunlight_demo() == run_sunlight_demo()


def test_snapshots_are_content_addressed_and_verified(result):
    snapshots = result["snapshots"]
    assert len(snapshots) == 2
    assert all(snapshot["verified"] for snapshot in snapshots)
    assert all(snapshot["source_url"] == AGENDA_URL for snapshot in snapshots)
    assert snapshots[0]["sha256"] != snapshots[1]["sha256"]
    assert [s["retrieved_at"] for s in snapshots] == sorted(s["retrieved_at"] for s in snapshots)
    comparison = result["snapshot_comparison"]
    assert comparison["content_changed"] is True
    assert comparison["source_url_changed"] is False
    assert comparison["fetch_status_changed"] is False


def test_agenda_diff_classifies_each_change(result):
    diff = result["agenda_diff"]
    assert [item["item_id"] for item in diff["added"]] == ["2026-035"]
    assert [item["item_id"] for item in diff["removed"]] == ["2026-034"]
    assert [entry["item_id"] for entry in diff["modified"]] == ["2026-032"]
    assert diff["modified"][0]["changed_fields"] == ["status"]
    assert sorted(item["item_id"] for item in diff["reordered"]) == ["2026-032", "2026-033"]
    assert diff["suppressed_removals"] is False
    assert diff["incomplete_fetch"] is False


def test_ruleclock_counts_down_from_fixed_clock(result):
    rule = result["ruleclock"]["rule"]
    countdown = result["ruleclock"]["countdown"]
    assert rule["document_id"] == "2026-04512"
    assert rule["pilot_tags"] == ["state:NY", "state:WY"]
    # 11:59:59 PM EDT on 2026-04-13.
    assert rule["comment_close_utc"] == "2026-04-14T03:59:59Z"
    assert countdown["reference_utc"] == GENERATED_AT
    assert countdown["status"] == "open"
    assert countdown["seconds_remaining"] == 41 * 86_400 + 3 * 3_600 + 59 * 60 + 59


def test_contract_trail_measures_bids_and_change_orders(result):
    contract = result["contract_trail"]
    assert contract["solicitation_id"] == "RFP-2026-07"
    assert contract["bid_count"] == 3
    assert contract["responsive_bid_count"] == 2
    assert contract["award_amount"] == "1150000.00"
    assert contract["change_order_pct_of_award"] == "11.74"
    assert contract["flags"] == ["change_order_amendment", "change_orders_exceed_threshold"]


def test_accessibility_index_scores_all_five_dimensions(result):
    index = result["accessibility_index"]
    assert [d["name"] for d in index["dimensions"]] == list(DIMENSIONS)
    assert len(index["dimensions"]) == 5
    by_name = {d["name"]: d for d in index["dimensions"]}
    assert all(d["status"] == "measured" and d["denominator"] == 3 for d in by_name.values())
    assert by_name["change_history"]["numerator"] == 1
    assert by_name["machine_readability"]["numerator"] == 2
    assert AGENDA_URL in by_name["timeliness"]["evidence_urls"]
    assert index["change_history_source_provided"] == 1
    assert index["change_history_crawler_reconstructed"] == 1


def test_civic_events_are_backed_by_latest_snapshot(result):
    events = result["civic_events"]
    latest = result["snapshots"][-1]
    assert sorted((e["change_kind"], e["record_id"]) for e in events) == [
        ("added", "2026-035"),
        ("modified", "2026-032"),
        ("removed", "2026-034"),
    ]
    for event in events:
        assert event["verification"] == {"status": "verified", "content_sha256": latest["sha256"]}
        assert event["observed_at"] == latest["retrieved_at"]
    modified = next(e for e in events if e["change_kind"] == "modified")
    assert (modified["field"], modified["before"], modified["after"]) == ("status", "scheduled", "tabled")


def test_portal_links_every_other_artifact(result):
    portal = result["artifacts"]["index.html"]
    assert portal.startswith("<!DOCTYPE html>")
    assert "<script" not in portal
    collector = _LinkCollector()
    collector.feed(portal)
    assert set(ARTIFACT_NAMES[1:]) <= set(collector.hrefs)
    for heading in ("AgendaDiff", "RuleClock", "ContractTrail", "5-D Accessibility Index"):
        assert heading in portal


def test_digest_reports_verified_events(result):
    digest = result["artifacts"]["digest.html"]
    assert "<script" not in digest
    assert "3 verified events; 0 unverified events excluded." in digest
    # Free-text before/after values are never reproduced in the digest.
    assert "tabled" not in digest


def test_atom_feed_parses_with_one_entry_per_event(result):
    root = ET.fromstring(result["artifacts"]["feed.atom"])
    assert root.tag == f"{ATOM}feed"
    entries = root.findall(f"{ATOM}entry")
    assert len(entries) == len(result["civic_events"])
    assert root.find(f"{ATOM}updated").text == result["snapshots"][-1]["retrieved_at"]


def test_rss_feed_parses_with_one_item_per_event(result):
    root = ET.fromstring(result["artifacts"]["feed.rss"])
    items = root.findall("./channel/item")
    assert len(items) == len(result["civic_events"])
    assert {item.find("link").text for item in items} == {AGENDA_URL}


def test_ics_lists_meeting_and_comment_deadline(result):
    ics = result["artifacts"]["hearings.ics"]
    assert ics.startswith("BEGIN:VCALENDAR\r\n")
    assert ics.endswith("END:VCALENDAR\r\n")
    assert "\n" not in ics.replace("\r\n", "")
    assert ics.count("BEGIN:VEVENT") == 2
    assert "DTSTAMP:20260304T000000Z" in ics
    assert "X-SUNLIGHT-EVENT-KIND:meeting" in ics
    assert "X-SUNLIGHT-EVENT-KIND:comment_deadline" in ics
    assert "DTSTART:20260414T035959Z" in ics


def test_briefing_summarises_each_stage(result):
    briefing = result["artifacts"]["briefing.txt"]
    assert briefing.startswith("Sunlight on Government citizen briefing\n")
    assert briefing.endswith("\n")
    for line in (
        "- added: 1",
        "- removed: 1",
        "- modified: 1",
        "- reordered: 2",
        "- 2026-04512: open, closes 2026-04-14T03:59:59Z (41 days 3 hours remaining)",
        "- flags: change_order_amendment, change_orders_exceed_threshold",
        "- change_history: 0.33 (1/3)",
    ):
        assert line in briefing.splitlines()


def test_writes_artifacts_to_new_nested_directory(tmp_path):
    out_dir = tmp_path / "portal" / "site"
    result = run_sunlight_demo(out_dir)
    assert result["out_dir"] == str(out_dir)
    assert result["written"] == [str(out_dir / name) for name in ARTIFACT_NAMES]
    assert sorted(p.name for p in out_dir.iterdir()) == sorted(ARTIFACT_NAMES)
    for name in ARTIFACT_NAMES:
        assert (out_dir / name).read_bytes() == result["artifacts"][name].encode("utf-8")


def test_accepts_string_path_and_overwrites_identically(tmp_path):
    first = run_sunlight_demo(str(tmp_path))
    digests = {
        name: hashlib.sha256((tmp_path / name).read_bytes()).hexdigest()
        for name in ARTIFACT_NAMES
    }
    (tmp_path / "feed.rss").write_text("stale", encoding="utf-8")
    second = run_sunlight_demo(str(tmp_path))
    assert first == second
    for name in ARTIFACT_NAMES:
        assert hashlib.sha256((tmp_path / name).read_bytes()).hexdigest() == digests[name]


def test_without_out_dir_nothing_is_written(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    run_sunlight_demo()
    assert list(tmp_path.iterdir()) == []


def test_runs_without_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("network access attempted")

    monkeypatch.setattr(socket, "socket", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    assert run_sunlight_demo()["artifacts"]["feed.atom"]
