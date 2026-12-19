"""Deterministic tests for meeting agenda snapshot change alerts."""
import copy

import pytest

from subnet_contracts.sunlight.meeting_agenda_change_diff import (
    AgendaChangeDiff,
    diff_meeting_agendas,
    format_agenda_diff_md,
)

BASE = "https://city.example.gov/agendas/2026-03-10"


def _agenda(**overrides):
    agenda = {
        "meeting_id": "council-2026-03-10",
        "source_url": BASE,
        "packets": [],
        "items": [
            {
                "item_id": "1",
                "title": "Approve minutes",
                "status": "scheduled",
            },
            {
                "item_id": "4.a",
                "title": "Zoning hearing",
                "status": "scheduled",
                "hearing_time": "2026-03-10T18:00",
                "location": "Council Chambers",
                "attachments": [
                    {"title": "Staff report", "url": "https://city.example.gov/4a.pdf"}
                ],
                "source_url": BASE + "#4a",
            },
        ],
    }
    agenda.update(overrides)
    return agenda


def _item(agenda, item_id):
    return next(item for item in agenda["items"] if item["item_id"] == item_id)


def test_identical_snapshots_have_no_changes():
    diff = diff_meeting_agendas(_agenda(), _agenda())
    assert isinstance(diff, AgendaChangeDiff)
    assert not diff.has_changes
    assert diff.meeting_id == "council-2026-03-10"
    md = format_agenda_diff_md(diff)
    assert "No changes between snapshots." in md
    assert "##" not in md


def test_added_item_uses_current_agenda_url():
    curr = _agenda()
    curr["items"].append({"item_id": "7", "title": "Budget amendment"})
    diff = diff_meeting_agendas(_agenda(), curr)
    assert [c.to_dict() for c in diff.added] == [
        {
            "kind": "added",
            "item_id": "7",
            "title": "Budget amendment",
            "source_url": BASE,
            "before": None,
            "after": None,
        }
    ]
    assert not diff.removed and not diff.moved and not diff.tabled


def test_removed_item_uses_previous_item_url():
    prev = _agenda(source_url=BASE + "?v=1")
    curr = _agenda(source_url=BASE + "?v=2")
    curr["items"] = [i for i in curr["items"] if i["item_id"] != "4.a"]
    diff = diff_meeting_agendas(prev, curr)
    assert [(c.item_id, c.source_url) for c in diff.removed] == [("4.a", BASE + "#4a")]

    curr["items"] = []
    prev["items"][1].pop("source_url")
    diff = diff_meeting_agendas(prev, curr)
    assert [(c.item_id, c.source_url) for c in diff.removed] == [
        ("1", BASE + "?v=1"),
        ("4.a", BASE + "?v=1"),
    ]


def test_tabled_status_change_is_reported_once():
    prev = _agenda()
    curr = _agenda()
    _item(curr, "4.a")["status"] = "Tabled"
    diff = diff_meeting_agendas(prev, curr)
    assert len(diff.tabled) == 1
    change = diff.tabled[0]
    assert (change.item_id, change.before, change.after) == ("4.a", "scheduled", "Tabled")
    # An item already tabled in both snapshots is not a new change.
    assert not diff_meeting_agendas(curr, copy.deepcopy(curr)).tabled


@pytest.mark.parametrize("status", ["deferred", "postponed", "withdrawn", "continued"])
def test_other_tabled_statuses(status):
    curr = _agenda()
    _item(curr, "1")["status"] = status
    assert [c.item_id for c in diff_meeting_agendas(_agenda(), curr).tabled] == ["1"]


def test_status_change_to_non_tabled_value_is_not_tabled():
    curr = _agenda()
    _item(curr, "1")["status"] = "approved"
    assert not diff_meeting_agendas(_agenda(), curr).has_changes


def test_moved_hearing_time_and_location():
    curr = _agenda()
    _item(curr, "4.a")["hearing_time"] = "2026-03-10T19:30"
    _item(curr, "4.a")["location"] = "Room 201"
    diff = diff_meeting_agendas(_agenda(), curr)
    assert [(c.kind, c.before, c.after, c.source_url) for c in diff.moved] == [
        ("moved_time", "2026-03-10T18:00", "2026-03-10T19:30", BASE + "#4a"),
        ("moved_location", "Council Chambers", "Room 201", BASE + "#4a"),
    ]


def test_whitespace_only_differences_are_ignored():
    curr = _agenda()
    _item(curr, "4.a")["location"] = "  Council   Chambers "
    assert not diff_meeting_agendas(_agenda(), curr).moved


def test_hearing_time_newly_listed():
    curr = _agenda()
    _item(curr, "1")["hearing_time"] = "2026-03-10T18:30"
    diff = diff_meeting_agendas(_agenda(), curr)
    assert [(c.kind, c.before, c.after) for c in diff.moved] == [
        ("moved_time", None, "2026-03-10T18:30")
    ]
    assert "from (not listed) to 2026-03-10T18:30" in format_agenda_diff_md(diff)


def test_new_packet_pdfs_on_items_and_agenda():
    curr = _agenda(packets=["https://city.example.gov/packets/full.pdf"])
    _item(curr, "4.a")["attachments"].extend(
        [
            {"title": "Site plan", "url": "https://city.example.gov/4a-site.PDF?dl=1"},
            {"title": "Map", "url": "https://city.example.gov/4a-map.png"},
        ]
    )
    _item(curr, "1")["attachments"] = "https://city.example.gov/minutes.pdf"
    diff = diff_meeting_agendas(_agenda(), curr)
    assert [(c.item_id, c.title, c.source_url) for c in diff.new_packets] == [
        (None, "", "https://city.example.gov/packets/full.pdf"),
        ("1", "Approve minutes", "https://city.example.gov/minutes.pdf"),
        ("4.a", "Site plan", "https://city.example.gov/4a-site.PDF?dl=1"),
    ]


def test_added_item_packets_are_new():
    curr = _agenda()
    curr["items"].append(
        {
            "item_id": "9",
            "title": "Contract award",
            "attachments": [{"url": "https://city.example.gov/9.pdf"}],
        }
    )
    diff = diff_meeting_agendas(_agenda(), curr)
    assert [c.item_id for c in diff.added] == ["9"]
    assert [(c.item_id, c.title) for c in diff.new_packets] == [("9", "Contract award")]


def test_removed_packet_is_not_reported():
    curr = _agenda()
    _item(curr, "4.a")["attachments"] = []
    assert not diff_meeting_agendas(_agenda(), curr).has_changes


def test_markdown_summary_is_factual_and_cites_sources():
    prev = _agenda()
    curr = _agenda(packets=["https://city.example.gov/packets/full.pdf"])
    curr["items"].append({"item_id": "7", "title": "Budget amendment"})
    _item(curr, "1")["status"] = "tabled"
    _item(curr, "4.a")["location"] = "Room 201"
    prev["items"].append({"item_id": "5", "title": "Fee schedule"})
    md = format_agenda_diff_md(diff_meeting_agendas(prev, curr))
    assert md == (
        "# Agenda changes: council-2026-03-10\n"
        "\n"
        f"Previous snapshot: <{BASE}>\n"
        f"Current snapshot: <{BASE}>\n"
        "\n"
        "## Added items\n"
        "\n"
        f"- Item 7: Budget amendment - added to the agenda. Source: <{BASE}>\n"
        "\n"
        "## Removed items\n"
        "\n"
        f"- Item 5: Fee schedule - no longer listed on the agenda. Source: <{BASE}>\n"
        "\n"
        "## Tabled items\n"
        "\n"
        "- Item 1: Approve minutes - status changed from scheduled to tabled."
        f" Source: <{BASE}>\n"
        "\n"
        "## Moved hearings\n"
        "\n"
        "- Item 4.a: Zoning hearing - hearing location changed from Council Chambers"
        f" to Room 201. Source: <{BASE}#4a>\n"
        "\n"
        "## New packet PDFs\n"
        "\n"
        "- Agenda - packet PDF attached."
        " Source: <https://city.example.gov/packets/full.pdf>\n"
    )


def test_output_is_deterministic_regardless_of_item_order():
    curr = _agenda()
    curr["items"].append({"item_id": "7", "title": "Budget amendment"})
    curr["items"].append({"item_id": "6", "title": "Parks report"})
    reversed_curr = copy.deepcopy(curr)
    reversed_curr["items"].reverse()
    a = diff_meeting_agendas(_agenda(), curr)
    b = diff_meeting_agendas(_agenda(), reversed_curr)
    assert a == b
    assert [c.item_id for c in a.added] == ["6", "7"]
    assert format_agenda_diff_md(a) == format_agenda_diff_md(b)


def test_inputs_are_not_mutated():
    prev, curr = _agenda(), _agenda()
    _item(curr, "1")["status"] = "tabled"
    snapshot = copy.deepcopy((prev, curr))
    diff_meeting_agendas(prev, curr)
    assert (prev, curr) == snapshot


def test_to_dict_lists_every_category():
    data = diff_meeting_agendas(_agenda(), _agenda()).to_dict()
    assert data == {
        "meeting_id": "council-2026-03-10",
        "prev_source_url": BASE,
        "curr_source_url": BASE,
        "added": [],
        "removed": [],
        "tabled": [],
        "moved": [],
        "new_packets": [],
    }


def test_missing_items_key_is_treated_as_empty():
    prev = _agenda()
    del prev["items"]
    diff = diff_meeting_agendas(prev, _agenda())
    assert [c.item_id for c in diff.added] == ["1", "4.a"]
    assert [c.item_id for c in diff.new_packets] == ["4.a"]


def test_different_meetings_are_rejected():
    with pytest.raises(ValueError, match="different meetings"):
        diff_meeting_agendas(_agenda(), _agenda(meeting_id="council-2026-03-24"))


def test_missing_meeting_id_is_rejected():
    with pytest.raises(ValueError, match="meeting_id"):
        diff_meeting_agendas(_agenda(meeting_id=""), _agenda(meeting_id=""))


@pytest.mark.parametrize(
    "url", [None, "", "ftp://city.example.gov/a", "city.example.gov/a", "https://"]
)
def test_non_http_agenda_source_url_is_rejected(url):
    with pytest.raises(ValueError, match="source_url"):
        diff_meeting_agendas(_agenda(), _agenda(source_url=url))


def test_bad_item_source_url_is_rejected():
    curr = _agenda()
    _item(curr, "1")["source_url"] = "javascript:alert(1)"
    with pytest.raises(ValueError, match="item '1' source_url"):
        diff_meeting_agendas(_agenda(), curr)


def test_bad_attachment_url_is_rejected():
    curr = _agenda()
    _item(curr, "1")["attachments"] = [{"title": "Packet", "url": "file:///tmp/x.pdf"}]
    with pytest.raises(ValueError, match="attachment url"):
        diff_meeting_agendas(_agenda(), curr)


def test_duplicate_item_ids_are_rejected():
    curr = _agenda()
    curr["items"].append({"item_id": "1", "title": "Duplicate"})
    with pytest.raises(ValueError, match="duplicate item_id"):
        diff_meeting_agendas(_agenda(), curr)


def test_item_without_id_is_rejected():
    curr = _agenda()
    curr["items"].append({"title": "No id"})
    with pytest.raises(ValueError, match="missing item_id"):
        diff_meeting_agendas(_agenda(), curr)


def test_non_mapping_inputs_are_rejected():
    with pytest.raises(TypeError):
        diff_meeting_agendas([], _agenda())
    curr = _agenda()
    curr["items"].append("7")
    with pytest.raises(TypeError):
        diff_meeting_agendas(_agenda(), curr)
