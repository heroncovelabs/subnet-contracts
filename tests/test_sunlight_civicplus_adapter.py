import hashlib
import json
from datetime import datetime, timedelta, timezone

import pytest

from subnet_contracts.sunlight.civicplus_adapter import (
    normalize_civicplus_packet,
    parse_civicplus_meetings,
)

BASE = "https://www.example-town.gov/AgendaCenter"

AGENDA_HTML = """<!DOCTYPE html>
<html><body>
<a href="/AgendaCenter">Agenda Center</a>
<div class="listing">
  <h2 id="cat2"><span>Planning Board</span></h2>
  <table>
    <tr class="catAgendaRow">
      <td><h3><strong aria-label="Agenda for February 12, 2024">Feb&nbsp;12, 2024</strong></h3>
        <p><a href="/AgendaCenter/ViewFile/Agenda/_02122024-310">Regular Meeting</a></p></td>
      <td class="minutes"><a href="/AgendaCenter/ViewFile/Minutes/_02122024-310">Minutes</a></td>
      <td class="downloads">
        <a href="/AgendaCenter/ViewFile/Agenda/_02122024-310?html=true">HTML</a>
        <a href="/AgendaCenter/ViewFile/Agenda/_02122024-310?packet=true">Packet</a>
        <a href="/AgendaCenter/ViewFile/Item/88?fileID=901">Site plan</a>
      </td>
    </tr>
  </table>
  <h2 id="cat1">Town Board</h2>
  <table>
    <tr class="catAgendaRow">
      <td><h3><strong>Jan 8, 2024</strong></h3>
        <p><a href="https://www.example-town.gov/AgendaCenter/ViewFile/Agenda/_01082024-300">Work Session</a></p></td>
      <td class="minutes"></td>
    </tr>
  </table>
</div>
</body></html>
"""

AGENDA_JSON = {
    "meetings": [
        {
            "AgendaId": "_03042024-400",
            "CategoryName": "Zoning Board of Appeals",
            "Title": "  Public   Hearing ",
            "MeetingDate": "2024-03-04T19:00:00",
            "AgendaUrl": "/AgendaCenter/ViewFile/Agenda/_03042024-400",
            "MinutesUrl": "/AgendaCenter/ViewFile/Minutes/_03042024-400",
            "Documents": [
                {"url": "/DocumentCenter/View/55/Staff-Report.pdf", "title": "Staff report"},
                {"url": "javascript:void(0)", "title": "Broken"},
            ],
        },
        {
            "id": 17,
            "category": "Village Board",
            "name": "Budget Workshop",
            "date": "/Date(1706814000000-0500)/",
        },
    ]
}


def _packet(**overrides):
    packet = {
        "url": BASE,
        "fetched_at": "2024-03-05T12:00:00Z",
        "status": 200,
        "content_type": "text/html; charset=utf-8",
        "body": AGENDA_HTML,
    }
    packet.update(overrides)
    return packet


# --- HTML listing pages -----------------------------------------------------


def test_html_listing_produces_canonical_meetings():
    meetings = parse_civicplus_meetings(AGENDA_HTML, base_url=BASE)

    assert [m["meeting_id"] for m in meetings] == ["_01082024-300", "_02122024-310"]
    work_session, planning = meetings
    assert work_session == {
        "meeting_id": "_01082024-300",
        "category": "Town Board",
        "title": "Work Session",
        "meeting_date": "2024-01-08",
        "official_url": "https://www.example-town.gov/AgendaCenter/ViewFile/Agenda/_01082024-300",
        "documents": [
            {
                "kind": "agenda",
                "url": "https://www.example-town.gov/AgendaCenter/ViewFile/Agenda/_01082024-300",
                "label": "Work Session",
                "format": "pdf",
            }
        ],
    }
    assert planning["category"] == "Planning Board"
    assert planning["title"] == "Regular Meeting"
    assert planning["meeting_date"] == "2024-02-12"
    assert [(d["kind"], d["format"]) for d in planning["documents"]] == [
        ("agenda", "pdf"),
        ("agenda_html", "html"),
        ("packet", "pdf"),
        ("minutes", "pdf"),
        ("attachment", "unknown"),
    ]
    assert planning["official_url"].endswith("/ViewFile/Agenda/_02122024-310")
    assert all(d["url"].startswith("https://www.example-town.gov/") for d in planning["documents"])


def test_html_parse_is_deterministic_for_str_and_bytes():
    first = parse_civicplus_meetings(AGENDA_HTML, base_url=BASE)
    second = parse_civicplus_meetings(AGENDA_HTML.encode("utf-8"), base_url=BASE)
    assert json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)


def test_html_date_falls_back_to_agenda_id():
    html = (
        "<table><tr><td><strong>Upcoming</strong>"
        '<a href="/AgendaCenter/ViewFile/Agenda/_11052024-12">Special Meeting</a>'
        "</td></tr></table>"
    )
    (meeting,) = parse_civicplus_meetings(html, base_url=BASE)
    assert meeting["meeting_date"] == "2024-11-05"
    assert meeting["category"] is None


def test_html_duplicate_links_are_merged_and_generic_labels_not_titles():
    html = (
        "<table><tr>"
        '<td><a href="/AgendaCenter/ViewFile/Agenda/_05062024-7">Download</a></td>'
        '<td><a href="/AgendaCenter/ViewFile/Agenda/_05062024-7#page=2">Agenda</a></td>'
        "</tr></table>"
    )
    (meeting,) = parse_civicplus_meetings(html, base_url=BASE)
    assert meeting["title"] is None
    assert len(meeting["documents"]) == 1
    assert meeting["documents"][0]["label"] == "Download"


def test_html_links_outside_rows_are_grouped_by_agenda_id():
    html = (
        "<h2>Harbor Commission</h2>"
        '<a href="/AgendaCenter/ViewFile/Minutes/_07012024-5?html=true">Minutes</a>'
        '<a href="/AgendaCenter/ViewFile/Agenda/_07012024-5">Monthly Meeting</a>'
    )
    (meeting,) = parse_civicplus_meetings(html, base_url=BASE)
    assert meeting["category"] == "Harbor Commission"
    assert meeting["title"] == "Monthly Meeting"
    assert [d["kind"] for d in meeting["documents"]] == ["agenda", "minutes_html"]


def test_html_ignores_unsafe_and_unrelated_links():
    html = (
        '<a href="javascript:alert(1)">x</a>'
        '<a href="mailto:clerk@example-town.gov">Clerk</a>'
        '<a href="/Archive.aspx?ADID=4">Archive</a>'
        '<a href="  ">blank</a><a>no href</a>'
    )
    assert parse_civicplus_meetings(html, base_url=BASE) == []


def test_empty_html_yields_no_meetings():
    assert parse_civicplus_meetings("", base_url=BASE) == []


# --- JSON payloads ----------------------------------------------------------


def test_json_payload_produces_canonical_meetings():
    meetings = parse_civicplus_meetings(AGENDA_JSON, base_url=BASE)

    assert [m["meeting_id"] for m in meetings] == ["17", "_03042024-400"]
    workshop, hearing = meetings
    assert workshop["meeting_date"] == "2024-02-01"
    assert workshop["category"] == "Village Board"
    assert workshop["official_url"] is None
    assert workshop["documents"] == []

    assert hearing["title"] == "Public Hearing"
    assert hearing["category"] == "Zoning Board of Appeals"
    assert hearing["meeting_date"] == "2024-03-04"
    assert [(d["kind"], d["format"], d["label"]) for d in hearing["documents"]] == [
        ("agenda", "pdf", None),
        ("minutes", "pdf", None),
        ("attachment", "pdf", "Staff report"),
    ]
    assert hearing["official_url"] == (
        "https://www.example-town.gov/AgendaCenter/ViewFile/Agenda/_03042024-400"
    )


def test_json_text_list_and_bom_accepted():
    text = "\N{ZERO WIDTH NO-BREAK SPACE}" + json.dumps(AGENDA_JSON["meetings"])
    assert parse_civicplus_meetings(text, base_url=BASE) == parse_civicplus_meetings(
        AGENDA_JSON, base_url=BASE
    )


def test_json_id_derived_from_agenda_url_and_unidentifiable_records_skipped():
    payload = [
        {"title": "Joint Meeting", "agendaUrl": "/AgendaCenter/ViewFile/Agenda/_09092024-77"},
        {"title": "No identifier"},
        "not a record",
        {"id": True},
    ]
    (meeting,) = parse_civicplus_meetings(payload, base_url=BASE)
    assert meeting["meeting_id"] == "_09092024-77"
    assert meeting["meeting_date"] == "2024-09-09"


def test_json_declared_document_kind_is_respected():
    payload = [{"id": "a1", "documents": [{"href": "https://files.example-town.gov/p", "type": "Packet"}]}]
    (meeting,) = parse_civicplus_meetings(payload, base_url=BASE)
    assert meeting["documents"][0]["kind"] == "packet"
    assert meeting["official_url"] == "https://files.example-town.gov/p"


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("2024-06-03", "2024-06-03"),
        ("2024-06-03T18:30:00Z", "2024-06-03"),
        ("06/03/2024", "2024-06-03"),
        ("June 3, 2024", "2024-06-03"),
        ("Sept. 3, 2024", "2024-09-03"),
        ("Posted Jun 3 2024", "2024-06-03"),
        ("/Date(1717372800000)/", "2024-06-03"),
        ("02/30/2024", None),
        ("Smarch 3, 2024", None),
        ("TBD", None),
        ("", None),
    ],
)
def test_json_date_formats(raw, expected):
    (meeting,) = parse_civicplus_meetings([{"id": "m", "meetingDate": raw}], base_url=BASE)
    assert meeting["meeting_date"] == expected


@pytest.mark.parametrize(
    "payload",
    ["{not json", '{"unexpected": 1}', "[1, 2"],
)
def test_malformed_json_raises_value_error(payload):
    with pytest.raises(ValueError):
        parse_civicplus_meetings(payload, base_url=BASE)


@pytest.mark.parametrize("base_url", ["", "/relative", "ftp://example-town.gov", None])
def test_invalid_base_url_rejected(base_url):
    with pytest.raises(ValueError):
        parse_civicplus_meetings("", base_url=base_url)


def test_unsupported_payload_type_rejected():
    with pytest.raises(TypeError):
        parse_civicplus_meetings(42, base_url=BASE)


# --- Fetch packets ----------------------------------------------------------


def test_complete_html_packet():
    record = normalize_civicplus_packet(_packet())

    assert record["source"] == "civicplus"
    assert record["source_url"] == BASE
    assert record["fetched_at"] == "2024-03-05T12:00:00Z"
    assert record["http_status"] == 200
    assert record["payload_format"] == "html"
    assert record["body_sha256"] == hashlib.sha256(AGENDA_HTML.encode("utf-8")).hexdigest()
    assert record["body_bytes"] == len(AGENDA_HTML.encode("utf-8"))
    assert record["meetings"] == parse_civicplus_meetings(AGENDA_HTML, base_url=BASE)
    assert record["completeness"] == {
        "complete": True,
        "issues": [],
        "meeting_count": 2,
        "document_count": 6,
        "meetings_missing_date": 0,
        "meetings_missing_agenda": 0,
        "meetings_with_minutes": 1,
        "skipped_records": 0,
        "skipped_documents": 0,
    }


def test_json_packet_reports_skipped_documents():
    record = normalize_civicplus_packet(
        _packet(body=json.dumps(AGENDA_JSON).encode("utf-8"), content_type="application/json")
    )
    assert record["payload_format"] == "json"
    completeness = record["completeness"]
    assert completeness["complete"] is False
    assert completeness["issues"] == ["skipped_documents"]
    assert completeness["skipped_documents"] == 1
    assert completeness["meetings_missing_agenda"] == 1


def test_packet_reports_http_error_without_parsing():
    record = normalize_civicplus_packet(_packet(status=503))
    assert record["meetings"] == []
    assert record["payload_format"] is None
    assert record["completeness"]["issues"] == ["http_status_not_ok"]
    assert record["completeness"]["complete"] is False


def test_packet_reports_empty_truncated_and_unparseable_bodies():
    empty = normalize_civicplus_packet(_packet(body=b"  \n", truncated=True))
    assert empty["completeness"]["issues"] == ["empty_body", "truncated_body"]

    broken = normalize_civicplus_packet(_packet(body="{oops", content_type="application/json"))
    assert broken["completeness"]["issues"] == ["unparseable_payload"]
    assert broken["meetings"] == []


def test_packet_reports_no_meetings_and_unattributed_attachments():
    body = '<a href="/AgendaCenter/ViewFile/Item/3?fileID=4">Exhibit</a>'
    record = normalize_civicplus_packet(_packet(body=body))
    assert record["completeness"]["issues"] == ["no_meetings_found", "skipped_documents"]
    assert record["completeness"]["skipped_documents"] == 1


def test_packet_reports_missing_dates_and_skipped_records():
    body = json.dumps([{"id": "x", "date": "TBD"}, {"title": "orphan"}])
    record = normalize_civicplus_packet(_packet(body=body, content_type=None))
    assert record["payload_format"] == "json"
    assert record["completeness"]["issues"] == ["meetings_missing_date", "skipped_records"]
    assert record["completeness"]["meetings_missing_date"] == 1
    assert record["completeness"]["skipped_records"] == 1


def test_packet_decodes_declared_charset():
    body = '<a href="/AgendaCenter/ViewFile/Agenda/_04012024-9">Café permit hearing</a>'
    record = normalize_civicplus_packet(
        _packet(body=body.encode("latin-1"), content_type="text/html; charset=ISO-8859-1")
    )
    assert record["meetings"][0]["title"] == "Café permit hearing"


def test_packet_timestamp_normalized_to_utc():
    offset = timezone(timedelta(hours=-5))
    record = normalize_civicplus_packet(_packet(fetched_at=datetime(2024, 3, 5, 7, 0, tzinfo=offset)))
    assert record["fetched_at"] == "2024-03-05T12:00:00Z"
    record = normalize_civicplus_packet(_packet(fetched_at="2024-03-05T07:00:00-05:00"))
    assert record["fetched_at"] == "2024-03-05T12:00:00Z"


@pytest.mark.parametrize(
    "overrides, error",
    [
        ({"url": "not a url"}, ValueError),
        ({"fetched_at": "2024-03-05T12:00:00"}, ValueError),
        ({"fetched_at": "yesterday"}, ValueError),
        ({"status": "200"}, ValueError),
        ({"status": True}, ValueError),
        ({"status": 42}, ValueError),
        ({"body": 123}, TypeError),
        ({"truncated": "no"}, TypeError),
    ],
)
def test_invalid_packets_rejected(overrides, error):
    with pytest.raises(error):
        normalize_civicplus_packet(_packet(**overrides))


def test_non_mapping_packet_rejected():
    with pytest.raises(TypeError):
        normalize_civicplus_packet([("url", BASE)])
