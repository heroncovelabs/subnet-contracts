import threading
from datetime import date, datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlsplit

import pytest

from subnet_contracts.sunlight.civicplus_agenda_fetcher import (
    BOARDS,
    AgendaBoard,
    FetchResponse,
    build_search_url,
    fetch_all_boards,
    fetch_board_agendas,
    get_board,
    urllib_transport,
)

FETCHED_AT = "2024-03-05T12:00:00Z"

LISTING_HTML = """<!DOCTYPE html>
<html><body>
<h2 id="cat2">Town Board</h2>
<table>
  <tr class="catAgendaRow">
    <td><strong aria-label="Agenda for February 15, 2024">Feb 15, 2024</strong>
      <a href="/AgendaCenter/ViewFile/Agenda/_02152024-1201">Regular Meeting</a></td>
    <td><a href="/AgendaCenter/ViewFile/Minutes/_02152024-1201">Minutes</a></td>
    <td><a href="/AgendaCenter/ViewFile/Agenda/_02152024-1201?packet=true">Packet</a></td>
  </tr>
  <tr class="catAgendaRow">
    <td><strong>Jan 4, 2024</strong>
      <a href="/AgendaCenter/ViewFile/Agenda/_01042024-1150">Organizational Meeting</a></td>
  </tr>
</table>
</body></html>
"""


class RecordingTransport:
    def __init__(self, response):
        self.response = response
        self.urls = []

    def __call__(self, url):
        self.urls.append(url)
        return self.response


def _query(url):
    return parse_qs(urlsplit(url).query, keep_blank_values=True)


# --- registry ----------------------------------------------------------------


def test_registry_covers_all_four_municipalities():
    places = {(board.municipality, board.state) for board in BOARDS}
    assert places == {
        ("Town of East Hampton", "NY"),
        ("Town of Bluffton", "SC"),
        ("Town of Jackson", "WY"),
        ("Town of Tuxedo", "NY"),
    }


def test_registry_keys_are_unique_and_sites_are_https():
    keys = [board.key for board in BOARDS]
    assert len(keys) == len(set(keys))
    for board in BOARDS:
        assert board.site_url.startswith("https://")
        assert not board.site_url.endswith("/")
        assert board.key.split(".")[0] in {"east_hampton_ny", "bluffton_sc", "jackson_wy", "tuxedo_ny"}


def test_get_board_returns_registered_board():
    board = get_board("bluffton_sc.town_council")
    assert board.municipality == "Town of Bluffton"
    assert board.board == "Town Council"


def test_get_board_unknown_key_raises():
    with pytest.raises(KeyError, match="nowhere"):
        get_board("nowhere.town_board")


def test_board_to_dict():
    board = get_board("tuxedo_ny.planning_board")
    assert board.to_dict() == {
        "key": "tuxedo_ny.planning_board",
        "municipality": "Town of Tuxedo",
        "state": "NY",
        "board": "Planning Board",
        "site_url": board.site_url,
        "category_id": board.category_id,
    }


# --- search URLs ---------------------------------------------------------------


def test_build_search_url_with_date_window():
    board = get_board("jackson_wy.town_council")
    url = build_search_url(board, start=date(2024, 1, 1), end=date(2024, 3, 31))
    parts = urlsplit(url)
    assert f"{parts.scheme}://{parts.netloc}" == board.site_url
    assert parts.path == "/AgendaCenter/Search/"
    query = _query(url)
    assert query["CIDs"] == [f"{board.category_id},"]
    assert query["startDate"] == ["01/01/2024"]
    assert query["endDate"] == ["03/31/2024"]
    assert query["term"] == [""]


def test_build_search_url_without_dates_leaves_bounds_blank():
    url = build_search_url(get_board("east_hampton_ny.town_board"))
    query = _query(url)
    assert query["startDate"] == [""]
    assert query["endDate"] == [""]


def test_build_search_url_is_deterministic():
    board = get_board("tuxedo_ny.town_board")
    window = {"start": date(2024, 5, 1), "end": date(2024, 5, 31)}
    assert build_search_url(board, **window) == build_search_url(board, **window)


def test_build_search_url_rejects_inverted_window():
    with pytest.raises(ValueError, match="start"):
        build_search_url(BOARDS[0], start=date(2024, 2, 1), end=date(2024, 1, 1))


@pytest.mark.parametrize("bad", ["2024-01-01", datetime(2024, 1, 1, tzinfo=timezone.utc), 20240101])
def test_build_search_url_rejects_non_date_bounds(bad):
    with pytest.raises(TypeError, match="start"):
        build_search_url(BOARDS[0], start=bad)


# --- fetching ------------------------------------------------------------------


def test_fetch_board_agendas_parses_listing():
    board = get_board("east_hampton_ny.town_board")
    transport = RecordingTransport(
        FetchResponse(200, LISTING_HTML.encode(), "text/html; charset=utf-8")
    )
    record = fetch_board_agendas(
        board, transport=transport, fetched_at=FETCHED_AT,
        start=date(2024, 1, 1), end=date(2024, 2, 29),
    )
    assert transport.urls == [build_search_url(board, start=date(2024, 1, 1), end=date(2024, 2, 29))]
    assert record["board"] == board.to_dict()
    assert record["source_url"] == transport.urls[0]
    assert record["fetched_at"] == FETCHED_AT
    assert record["payload_format"] == "html"
    assert [m["meeting_date"] for m in record["meetings"]] == ["2024-01-04", "2024-02-15"]
    february = record["meetings"][1]
    assert february["category"] == "Town Board"
    assert february["title"] == "Regular Meeting"
    assert february["official_url"] == f"{board.site_url}/AgendaCenter/ViewFile/Agenda/_02152024-1201"
    assert [doc["kind"] for doc in february["documents"]] == ["agenda", "packet", "minutes"]
    assert record["completeness"]["complete"] is True
    assert record["completeness"]["meetings_with_minutes"] == 1


def test_fetch_board_agendas_is_deterministic():
    board = get_board("bluffton_sc.planning_commission")
    response = FetchResponse(200, LISTING_HTML, "text/html")
    first = fetch_board_agendas(board, transport=RecordingTransport(response), fetched_at=FETCHED_AT)
    second = fetch_board_agendas(board, transport=RecordingTransport(response), fetched_at=FETCHED_AT)
    assert first == second


def test_fetch_board_agendas_accepts_datetime_fetched_at():
    record = fetch_board_agendas(
        BOARDS[0],
        transport=RecordingTransport(FetchResponse(200, LISTING_HTML, "text/html")),
        fetched_at=datetime(2024, 3, 5, 12, 0, tzinfo=timezone.utc),
    )
    assert record["fetched_at"] == FETCHED_AT


def test_fetch_board_agendas_reports_http_error_status():
    record = fetch_board_agendas(
        BOARDS[0],
        transport=RecordingTransport(FetchResponse(503, b"Service Unavailable", "text/plain")),
        fetched_at=FETCHED_AT,
    )
    assert record["http_status"] == 503
    assert record["meetings"] == []
    assert record["completeness"]["complete"] is False
    assert "http_status_not_ok" in record["completeness"]["issues"]


def test_fetch_board_agendas_reports_empty_listing():
    record = fetch_board_agendas(
        BOARDS[0],
        transport=RecordingTransport(FetchResponse(200, "<html><body>No agendas</body></html>", "text/html")),
        fetched_at=FETCHED_AT,
    )
    assert record["completeness"]["issues"] == ["no_meetings_found"]


def test_fetch_board_agendas_flags_truncated_body():
    record = fetch_board_agendas(
        BOARDS[0],
        transport=RecordingTransport(FetchResponse(200, LISTING_HTML, "text/html", truncated=True)),
        fetched_at=FETCHED_AT,
    )
    assert "truncated_body" in record["completeness"]["issues"]
    assert len(record["meetings"]) == 2


def test_fetch_board_agendas_rejects_naive_fetched_at():
    with pytest.raises(ValueError, match="fetched_at"):
        fetch_board_agendas(
            BOARDS[0],
            transport=RecordingTransport(FetchResponse(200, LISTING_HTML)),
            fetched_at=datetime(2024, 3, 5, 12, 0),
        )


def test_fetch_board_agendas_propagates_transport_errors():
    def failing(url):
        raise OSError("connection refused")

    with pytest.raises(OSError, match="refused"):
        fetch_board_agendas(BOARDS[0], transport=failing, fetched_at=FETCHED_AT)


def test_fetch_all_boards_fetches_every_board_in_key_order():
    transport = RecordingTransport(FetchResponse(200, LISTING_HTML, "text/html"))
    records = fetch_all_boards(transport=transport, fetched_at=FETCHED_AT)
    keys = [record["board"]["key"] for record in records]
    assert keys == sorted(board.key for board in BOARDS)
    assert len(transport.urls) == len(BOARDS)


def test_fetch_all_boards_with_subset_and_window():
    boards = [get_board("tuxedo_ny.town_board"), get_board("east_hampton_ny.planning_board")]
    transport = RecordingTransport(FetchResponse(200, LISTING_HTML, "text/html"))
    records = fetch_all_boards(
        transport=transport, fetched_at=FETCHED_AT, boards=boards,
        start=date(2024, 1, 1), end=date(2024, 1, 31),
    )
    assert [record["board"]["key"] for record in records] == [
        "east_hampton_ny.planning_board", "tuxedo_ny.town_board",
    ]
    assert all(_query(url)["endDate"] == ["01/31/2024"] for url in transport.urls)


def test_custom_board_is_supported():
    board = AgendaBoard("example.council", "Village of Example", "NY", "Council",
                        "https://example.org", 9)
    transport = RecordingTransport(FetchResponse(200, LISTING_HTML, "text/html"))
    record = fetch_board_agendas(board, transport=transport, fetched_at=FETCHED_AT)
    assert transport.urls[0].startswith("https://example.org/AgendaCenter/Search/?")
    assert record["meetings"][0]["official_url"].startswith("https://example.org/")


# --- urllib transport (loopback only) -----------------------------------------------


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.startswith("/missing"):
            self.send_response(404)
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            self.wfile.write(b"not found")
            return
        body = LISTING_HTML.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture
def local_server():
    server = HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


def test_urllib_transport_reads_response(local_server):
    response = urllib_transport(timeout=5)(f"{local_server}/AgendaCenter/Search/")
    assert response.status == 200
    assert response.body == LISTING_HTML.encode()
    assert response.content_type == "text/html; charset=utf-8"
    assert response.truncated is False


def test_urllib_transport_returns_http_errors(local_server):
    response = urllib_transport(timeout=5)(f"{local_server}/missing")
    assert response.status == 404
    assert response.body == b"not found"


def test_urllib_transport_truncates_large_bodies(local_server):
    response = urllib_transport(timeout=5, max_bytes=10)(f"{local_server}/AgendaCenter/Search/")
    assert response.body == LISTING_HTML.encode()[:10]
    assert response.truncated is True
