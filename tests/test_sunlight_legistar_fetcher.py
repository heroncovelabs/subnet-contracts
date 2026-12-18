import datetime
import json
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit

import pytest

from subnet_contracts.sunlight.agenda_diff import diff_agendas
from subnet_contracts.sunlight.legistar_adapter import LegistarSchemaError
from subnet_contracts.sunlight.legistar_fetcher import (
    NYC_CLIENT,
    LegistarFetchError,
    build_event_items_url,
    build_events_url,
    fetch_agenda_snapshots,
    fetch_event_items,
    fetch_events,
)

FETCHED_AT = "2026-03-01T12:00:00Z"
WINDOW = {"start_date": "2026-03-01", "end_date": "2026-04-01"}


def _event(event_id, date="2026-03-05T00:00:00", time="10:00 AM", **overrides):
    event = {
        "EventId": event_id,
        "EventBodyName": "City Council",
        "EventDate": date,
        "EventTime": time,
        "EventLocation": "Council Chambers - City Hall",
        "EventAgendaStatusName": "Final",
        "EventMinutesStatusName": "Draft",
        "EventLastModifiedUtc": "2026-02-28T15:04:05.12",
        "EventInSiteURL": f"https://legistar.council.nyc.gov/MeetingDetail.aspx?ID={event_id}",
        "EventAgendaFile": None,
        "EventMinutesFile": None,
    }
    event.update(overrides)
    return event


def _item(item_id, sequence, matter_id=None, title="A Local Law in relation to street trees"):
    return {
        "EventItemId": item_id,
        "EventItemAgendaSequence": sequence,
        "EventItemAgendaNumber": str(sequence),
        "EventItemTitle": title,
        "EventItemMatterId": matter_id,
        "EventItemMatterFile": None if matter_id is None else f"Int {matter_id:04d}-2026",
        "EventItemMatterType": None if matter_id is None else "Introduction",
        "EventItemMatterStatus": None,
        "EventItemActionName": None,
        "EventItemPassedFlagName": None,
        "EventItemMatterAttachments": [],
    }


class FakeHttp:
    """Route requests by URL path (and ``$skip`` for event pages)."""

    def __init__(self, events=(), items=None, failures=(), page_size=None):
        self.events = list(events)
        self.items = items or {}
        self.failures = set(failures)
        self.page_size = page_size
        self.calls = []

    def __call__(self, url):
        self.calls.append(url)
        parts = urlsplit(url)
        query = parse_qs(parts.query)
        path = parts.path
        if path in self.failures:
            raise URLError("connection refused")
        if path.endswith("/events"):
            skip = int(query["$skip"][0])
            top = int(query["$top"][0])
            return json.dumps(self.events[skip : skip + top]).encode("utf-8")
        if path.endswith("/eventitems"):
            event_id = int(path.split("/")[-2])
            return json.dumps(self.items.get(event_id, []))
        raise AssertionError(f"unexpected URL {url}")


# -- URL building -----------------------------------------------------------


def test_build_events_url_filters_window_and_orders():
    url = build_events_url(NYC_CLIENT, start_date="2026-03-01", end_date=datetime.date(2026, 4, 1))
    parts = urlsplit(url)
    assert parts.scheme == "https"
    assert parts.netloc == "webapi.legistar.com"
    assert parts.path == "/v1/nyc/events"
    query = parse_qs(parts.query)
    assert query["$filter"] == [
        "EventDate ge datetime'2026-03-01' and EventDate lt datetime'2026-04-01'"
    ]
    assert query["$orderby"] == ["EventDate,EventId"]
    assert query["$top"] == ["1000"]
    assert query["$skip"] == ["0"]


def test_build_events_url_is_deterministic():
    first = build_events_url("nyc", **WINDOW, body_name="City Council")
    second = build_events_url("nyc", **WINDOW, body_name="City Council")
    assert first == second


def test_build_events_url_body_filter_escapes_quotes():
    url = build_events_url("suffolkcountyny", **WINDOW, body_name="  Children's   Committee ")
    query = parse_qs(urlsplit(url).query)
    assert query["$filter"][0].endswith("EventBodyName eq 'Children''s Committee'")
    assert "/v1/suffolkcountyny/events" in url


@pytest.mark.parametrize(
    "kwargs, message",
    [
        ({"start_date": "2026-04-01", "end_date": "2026-03-01"}, "end_date"),
        ({"start_date": "2026-03-01", "end_date": "2026-03-01"}, "end_date"),
        ({"start_date": "03/01/2026", "end_date": "2026-04-01"}, "start_date"),
        ({"start_date": datetime.datetime(2026, 3, 1), "end_date": "2026-04-01"}, "start_date"),
        ({**WINDOW, "top": 0}, "top"),
        ({**WINDOW, "top": 1001}, "top"),
        ({**WINDOW, "top": True}, "top"),
        ({**WINDOW, "skip": -1}, "skip"),
        ({**WINDOW, "body_name": "   "}, "body_name"),
    ],
)
def test_build_events_url_rejects_bad_arguments(kwargs, message):
    with pytest.raises(ValueError, match=message):
        build_events_url("nyc", **kwargs)


@pytest.mark.parametrize("client", ["NYC", "", "nyc/../x", None, "a b"])
def test_invalid_client_slug_rejected(client):
    with pytest.raises(ValueError, match="client"):
        build_events_url(client, **WINDOW)
    with pytest.raises(ValueError, match="client"):
        build_event_items_url(client, 1)


def test_build_event_items_url_requests_attachments():
    url = build_event_items_url("nyc", 21001)
    parts = urlsplit(url)
    assert parts.path == "/v1/nyc/events/21001/eventitems"
    assert parse_qs(parts.query) == {"AgendaNote": ["1"], "MinutesNote": ["1"], "Attachments": ["1"]}


@pytest.mark.parametrize("event_id", [0, -5, True, "21001", 1.5])
def test_build_event_items_url_rejects_bad_event_id(event_id):
    with pytest.raises(ValueError, match="event_id"):
        build_event_items_url("nyc", event_id)


# -- fetch_events -----------------------------------------------------------


def test_fetch_events_paginates_until_short_page():
    events = [_event(event_id) for event_id in range(1, 6)]
    http = FakeHttp(events=events)
    records = fetch_events("nyc", **WINDOW, http_get=http, page_size=2)
    assert [record["EventId"] for record in records] == [1, 2, 3, 4, 5]
    skips = [parse_qs(urlsplit(url).query)["$skip"][0] for url in http.calls]
    assert skips == ["0", "2", "4"]


def test_fetch_events_exact_multiple_requests_trailing_empty_page():
    http = FakeHttp(events=[_event(1), _event(2)])
    assert len(fetch_events("nyc", **WINDOW, http_get=http, page_size=2)) == 2
    assert len(http.calls) == 2


def test_fetch_events_empty_window():
    http = FakeHttp()
    assert fetch_events("nyc", **WINDOW, http_get=http) == []
    assert len(http.calls) == 1


def test_fetch_events_raises_when_page_limit_exceeded():
    http = FakeHttp(events=[_event(event_id) for event_id in range(1, 6)])
    with pytest.raises(LegistarFetchError, match="more than 2 pages"):
        fetch_events("nyc", **WINDOW, http_get=http, page_size=2, max_pages=2)


@pytest.mark.parametrize("max_pages", [0, -1, True])
def test_fetch_events_rejects_bad_max_pages(max_pages):
    with pytest.raises(ValueError, match="max_pages"):
        fetch_events("nyc", **WINDOW, http_get=FakeHttp(), max_pages=max_pages)


def test_fetch_events_appends_token_to_requests_only():
    token = "hunter2"
    http = FakeHttp(events=[_event(1)])
    fetch_events("nyc", **WINDOW, http_get=http, token=token)
    assert parse_qs(urlsplit(http.calls[0]).query)["token"] == [token]


def test_fetch_events_rejects_empty_token():
    with pytest.raises(ValueError, match="token"):
        fetch_events("nyc", **WINDOW, http_get=FakeHttp(), token="")


def test_transport_errors_are_wrapped_without_token():
    def failing(url):
        raise HTTPError(url, 503, "Service Unavailable", {}, None)

    with pytest.raises(LegistarFetchError) as info:
        fetch_events("nyc", **WINDOW, http_get=failing, token="hunter2")
    assert "hunter2" not in str(info.value)
    assert info.value.url.startswith("https://webapi.legistar.com/v1/nyc/events?")
    assert isinstance(info.value.__cause__, HTTPError)


@pytest.mark.parametrize(
    "body, error, message",
    [
        (b"<html>maintenance</html>", LegistarFetchError, "invalid JSON"),
        (b"\xff\xfe\x00", LegistarFetchError, "UTF-8"),
        (None, LegistarFetchError, "bytes or str"),
        (b'{"Message": "error"}', LegistarSchemaError, "JSON array"),
        (b"[1, 2]", LegistarSchemaError, r"events\[page 0\]\[0\]"),
    ],
)
def test_fetch_events_rejects_bad_bodies(body, error, message):
    with pytest.raises(error, match=message):
        fetch_events("nyc", **WINDOW, http_get=lambda url: body)


def test_fetch_events_accepts_utf8_bom():
    body = b"\xef\xbb\xbf" + json.dumps([_event(1)]).encode("utf-8")
    assert fetch_events("nyc", **WINDOW, http_get=lambda url: body)[0]["EventId"] == 1


# -- fetch_event_items ------------------------------------------------------


def test_fetch_event_items_returns_raw_records():
    http = FakeHttp(items={7: [_item(70, 1, matter_id=500)]})
    records = fetch_event_items("nyc", 7, http_get=http)
    assert records == [_item(70, 1, matter_id=500)]
    assert urlsplit(http.calls[0]).path == "/v1/nyc/events/7/eventitems"


# -- fetch_agenda_snapshots -------------------------------------------------


def test_fetch_agenda_snapshots_happy_path():
    http = FakeHttp(
        events=[
            _event(2, date="2026-03-10T00:00:00", time="1:30 PM", EventBodyName="Committee on Finance"),
            _event(1),
        ],
        items={
            1: [_item(12, 2, matter_id=501), _item(11, 1, matter_id=500, title="Roll Call")],
            2: [],
        },
    )
    snapshots = fetch_agenda_snapshots("nyc", **WINDOW, fetched_at=FETCHED_AT, http_get=http)
    assert [snapshot["snapshot_id"] for snapshot in snapshots] == [
        "legistar:nyc:event:1",
        "legistar:nyc:event:2",
    ]
    first = snapshots[0]
    assert first["fetch_status"] == "complete"
    assert first["fetched_at"] == FETCHED_AT
    assert first["source_url"] == build_event_items_url("nyc", 1)
    assert "error" not in first
    assert "agenda_items" not in first["event"]
    assert first["event"]["meeting_start_local"] == "2026-03-05T10:00:00"
    assert first["event"]["matter_ids"] == ["legistar:nyc:matter:500", "legistar:nyc:matter:501"]
    assert [item["item_id"] for item in first["items"]] == [11, 12]
    assert snapshots[1]["event"]["body"] == "Committee on Finance"
    assert snapshots[1]["items"] == []
    json.dumps(snapshots)


def test_fetch_agenda_snapshots_is_deterministic():
    def run():
        http = FakeHttp(events=[_event(1)], items={1: [_item(11, 1)]})
        return fetch_agenda_snapshots("nyc", **WINDOW, fetched_at=FETCHED_AT, http_get=http)

    assert json.dumps(run(), sort_keys=True) == json.dumps(run(), sort_keys=True)


def test_fetch_agenda_snapshots_normalizes_fetched_at_to_utc():
    http = FakeHttp(events=[_event(1)])
    snapshots = fetch_agenda_snapshots(
        "nyc", **WINDOW, fetched_at="2026-03-01T07:00:00-05:00", http_get=http
    )
    assert snapshots[0]["fetched_at"] == "2026-03-01T12:00:00Z"


@pytest.mark.parametrize("fetched_at", ["2026-03-01T12:00:00", "yesterday", None])
def test_fetch_agenda_snapshots_requires_aware_fetched_at(fetched_at):
    with pytest.raises(ValueError, match="fetched_at"):
        fetch_agenda_snapshots("nyc", **WINDOW, fetched_at=fetched_at, http_get=FakeHttp())


def test_item_fetch_failure_marks_snapshot_partial():
    http = FakeHttp(
        events=[_event(1), _event(2)],
        items={2: [_item(21, 1)]},
        failures={"/v1/nyc/events/1/eventitems"},
    )
    snapshots = fetch_agenda_snapshots(
        "nyc", **WINDOW, fetched_at=FETCHED_AT, http_get=http, token="hunter2"
    )
    failed, ok = snapshots
    assert failed["fetch_status"] == "partial"
    assert failed["items"] == []
    assert "connection refused" in failed["error"]
    assert "hunter2" not in json.dumps(snapshots)
    assert ok["fetch_status"] == "complete"
    assert [item["item_id"] for item in ok["items"]] == [21]


def test_events_listing_failure_raises():
    http = FakeHttp(failures={"/v1/nyc/events"})
    with pytest.raises(LegistarFetchError, match="request failed"):
        fetch_agenda_snapshots("nyc", **WINDOW, fetched_at=FETCHED_AT, http_get=http)


def test_schema_drift_in_items_raises():
    bad_item = _item(11, 1)
    del bad_item["EventItemId"]
    http = FakeHttp(events=[_event(1)], items={1: [bad_item]})
    with pytest.raises(LegistarSchemaError, match="EventItemId"):
        fetch_agenda_snapshots("nyc", **WINDOW, fetched_at=FETCHED_AT, http_get=http)


def test_duplicate_events_across_pages_raise():
    http = FakeHttp(events=[_event(1), _event(1)])
    with pytest.raises(LegistarSchemaError, match="duplicate"):
        fetch_agenda_snapshots("nyc", **WINDOW, fetched_at=FETCHED_AT, http_get=http, page_size=1)


def test_body_filter_passed_through_to_events_request():
    http = FakeHttp(events=[_event(1)])
    fetch_agenda_snapshots(
        "nyc", **WINDOW, fetched_at=FETCHED_AT, http_get=http, body_name="City Council"
    )
    events_query = parse_qs(urlsplit(http.calls[0]).query)
    assert "EventBodyName eq 'City Council'" in events_query["$filter"][0]


# -- AgendaDiff integration -------------------------------------------------


def _snapshot(items, failures=()):
    http = FakeHttp(events=[_event(1)], items={1: items}, failures=failures)
    return fetch_agenda_snapshots("nyc", **WINDOW, fetched_at=FETCHED_AT, http_get=http)[0]


def test_snapshots_feed_agenda_diff():
    before = _snapshot([_item(11, 1), _item(12, 2), _item(13, 3)])
    after = _snapshot([_item(11, 1), _item(12, 2, title="Amended title"), _item(14, 3)])
    result = diff_agendas(before, after).to_dict()
    assert [entry["item_id"] for entry in result["added"]] == [14]
    assert [entry["item_id"] for entry in result["removed"]] == [13]
    assert [str(entry["item_id"]) for entry in result["modified"]] == ["12"]
    assert result["reordered"] == []


def test_partial_snapshot_suppresses_removals_in_agenda_diff():
    before = _snapshot([_item(11, 1), _item(12, 2)])
    after = _snapshot([], failures={"/v1/nyc/events/1/eventitems"})
    result = diff_agendas(before, after)
    assert result.removals_suppressed
    assert list(result.removed_items) == []
