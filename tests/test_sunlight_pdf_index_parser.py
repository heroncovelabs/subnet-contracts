import pytest

from subnet_contracts.sunlight.pdf_index_parser import KINDS, extract_pdf_links

PAGE_URL = "https://records.example.gov/council/meetings/index.html"


def links(body, base_url=PAGE_URL):
    return extract_pdf_links(f"<html><body>{body}</body></html>", base_url)


def test_extracts_dated_agenda_minutes_and_packet():
    result = links(
        '<a href="2026-03-04-agenda.pdf">Regular Meeting Agenda - March 4, 2026</a>'
        '<a href="2026-03-04-packet.pdf">Agenda Packet - March 4, 2026</a>'
        '<a href="2026-02-18-minutes.pdf">Minutes - February 18, 2026</a>'
    )
    assert result == [
        {
            "url": "https://records.example.gov/council/meetings/2026-02-18-minutes.pdf",
            "kind": "minutes",
            "date": "2026-02-18",
            "text": "Minutes - February 18, 2026",
        },
        {
            "url": "https://records.example.gov/council/meetings/2026-03-04-agenda.pdf",
            "kind": "agenda",
            "date": "2026-03-04",
            "text": "Regular Meeting Agenda - March 4, 2026",
        },
        {
            "url": "https://records.example.gov/council/meetings/2026-03-04-packet.pdf",
            "kind": "packet",
            "date": "2026-03-04",
            "text": "Agenda Packet - March 4, 2026",
        },
    ]


def test_resolves_relative_root_relative_and_protocol_relative_urls():
    result = links(
        '<a href="../archive/agenda-2026-01-07.pdf">Agenda</a>'
        '<a href="/files/minutes-2026-01-08.pdf">Minutes</a>'
        '<a href="//cdn.example.gov/packet-2026-01-09.pdf">Packet</a>'
        '<a href="https://other.example.org/agenda-2026-01-10.pdf">Agenda</a>'
    )
    assert [entry["url"] for entry in result] == [
        "https://records.example.gov/council/archive/agenda-2026-01-07.pdf",
        "https://records.example.gov/files/minutes-2026-01-08.pdf",
        "https://cdn.example.gov/packet-2026-01-09.pdf",
        "https://other.example.org/agenda-2026-01-10.pdf",
    ]


def test_base_element_overrides_page_url():
    html = (
        '<html><head><base href="/docs/2026/"></head><body>'
        '<a href="agenda-2026-05-06.pdf">Agenda</a></body></html>'
    )
    [entry] = extract_pdf_links(html, PAGE_URL)
    assert entry["url"] == "https://records.example.gov/docs/2026/agenda-2026-05-06.pdf"


def test_deduplicates_links_differing_only_by_fragment_or_host_case():
    result = links(
        '<a href="agenda-2026-03-04.pdf"></a>'
        '<a href="agenda-2026-03-04.pdf#page=2">Agenda March 4, 2026</a>'
        '<a href="HTTPS://RECORDS.EXAMPLE.GOV/council/meetings/agenda-2026-03-04.pdf">'
        "Download</a>"
    )
    assert result == [
        {
            "url": "https://records.example.gov/council/meetings/agenda-2026-03-04.pdf",
            "kind": "agenda",
            "date": "2026-03-04",
            "text": "Agenda March 4, 2026",
        }
    ]


def test_query_strings_are_kept_distinct():
    result = links(
        '<a href="viewfile.pdf?id=1">Agenda 2026-03-04</a>'
        '<a href="viewfile.pdf?id=2">Agenda 2026-03-18</a>'
    )
    assert [entry["url"].rsplit("?", 1)[1] for entry in result] == ["id=1", "id=2"]


@pytest.mark.parametrize(
    "text, expected",
    [
        ("Agenda 2026-03-04", "2026-03-04"),
        ("Agenda 2026_3_4", "2026-03-04"),
        ("Agenda 2026.03.04", "2026-03-04"),
        ("Agenda 20260304", "2026-03-04"),
        ("Agenda 03/04/2026", "2026-03-04"),
        ("Agenda 3-4-2026", "2026-03-04"),
        ("Agenda March 4, 2026", "2026-03-04"),
        ("Agenda Mar. 4 2026", "2026-03-04"),
        ("Agenda Sept 21st, 2026", "2026-09-21"),
        ("Agenda 4 March 2026", "2026-03-04"),
        ("Agenda 21st Sep 2026", "2026-09-21"),
        ("AGENDA DECEMBER 1, 2026", "2026-12-01"),
    ],
)
def test_date_formats_in_link_text(text, expected):
    [entry] = links(f'<a href="file.pdf">{text}</a>')
    assert entry["date"] == expected


def test_date_falls_back_to_url_path():
    [entry] = links('<a href="/minutes/Minutes_2026_02_18.pdf">Download</a>')
    assert entry["date"] == "2026-02-18"
    assert entry["kind"] == "minutes"


def test_percent_encoded_path_date_is_found():
    [entry] = links('<a href="Agenda%20March%204%202026.pdf">PDF</a>')
    assert entry["date"] == "2026-03-04"
    assert entry["url"].endswith("/Agenda%20March%204%202026.pdf")


def test_text_date_takes_precedence_over_path_date():
    [entry] = links('<a href="upload-2026-01-02.pdf">Agenda 2026-03-04</a>')
    assert entry["date"] == "2026-03-04"


def test_earliest_date_in_text_wins():
    [entry] = links('<a href="a.pdf">Minutes of March 4, 2026 approved 2026-03-18</a>')
    assert entry["date"] == "2026-03-04"


def test_impossible_dates_are_ignored():
    [entry] = links('<a href="a.pdf">Agenda 2026-02-30, 13/45/2026</a>')
    assert entry["date"] is None


def test_invalid_date_skipped_for_later_valid_one():
    [entry] = links('<a href="a.pdf">Agenda 2026-02-30 rescheduled 2026-03-02</a>')
    assert entry["date"] == "2026-03-02"


def test_digits_embedded_in_longer_numbers_are_not_dates():
    [entry] = links('<a href="a.pdf">Agenda item 1202603041</a>')
    assert entry["date"] is None


@pytest.mark.parametrize(
    "text, expected",
    [
        ("Agenda Packet", "packet"),
        ("Minutes and Agenda", "minutes"),
        ("AGENDA", "agenda"),
        ("Budget Report", "other"),
    ],
)
def test_kind_classification(text, expected):
    [entry] = links(f'<a href="doc-2026-03-04.pdf">{text}</a>')
    assert entry["kind"] == expected
    assert expected in KINDS


def test_kind_falls_back_to_url_path():
    [entry] = links('<a href="/packets/2026-03-04.pdf">View</a>')
    assert entry["kind"] == "packet"


def test_ignores_non_pdf_and_non_http_links():
    result = links(
        '<a href="agenda.html">Agenda 2026-03-04</a>'
        '<a href="mailto:clerk@example.gov">Clerk</a>'
        '<a href="javascript:void(0)">Agenda.pdf</a>'
        '<a href="ftp://files.example.gov/agenda.pdf">Agenda</a>'
        '<a name="top">Top</a>'
        '<a href="">Empty</a>'
        '<a href="agenda.pdf.zip">Archive</a>'
        '<a href="AGENDA-2026-03-04.PDF">Agenda</a>'
    )
    assert [entry["url"] for entry in result] == [
        "https://records.example.gov/council/meetings/AGENDA-2026-03-04.PDF"
    ]


def test_link_text_whitespace_entities_and_nested_markup():
    [entry] = links(
        '<a href="a.pdf?x=1&amp;y=2">\n  <span>Agenda</span>\n &amp; <b>Notice</b>\n'
        "  &ndash; March&nbsp;4, 2026 </a>"
    )
    assert entry["url"].endswith("/a.pdf?x=1&y=2")
    assert entry["text"] == "Agenda & Notice – March 4, 2026"
    assert entry["date"] == "2026-03-04"


def test_unclosed_anchor_ends_at_next_anchor_and_document_end():
    result = links('<a href="agenda-2026-03-04.pdf">Agenda<a href="minutes-2026-03-04.pdf">Minutes')
    assert [(entry["kind"], entry["text"]) for entry in result] == [
        ("agenda", "Agenda"),
        ("minutes", "Minutes"),
    ]


def test_sort_order_puts_undated_last_then_kind_then_url():
    result = links(
        '<a href="z.pdf">Report</a>'
        '<a href="b.pdf">Agenda</a>'
        '<a href="p-2026-01-01.pdf">Packet</a>'
        '<a href="m-2026-01-01.pdf">Minutes</a>'
        '<a href="a-2026-01-01.pdf">Agenda</a>'
        '<a href="a-2025-12-01.pdf">Agenda</a>'
    )
    assert [entry["url"].rsplit("/", 1)[1] for entry in result] == [
        "a-2025-12-01.pdf",
        "a-2026-01-01.pdf",
        "m-2026-01-01.pdf",
        "p-2026-01-01.pdf",
        "b.pdf",
        "z.pdf",
    ]


def test_output_is_deterministic_regardless_of_link_order():
    anchors = [
        '<a href="agenda-2026-03-04.pdf">Agenda</a>',
        '<a href="minutes-2026-02-18.pdf">Minutes</a>',
        '<a href="packet-2026-03-04.pdf">Packet</a>',
        '<a href="notice.pdf">Notice</a>',
    ]
    forward = links("".join(anchors))
    backward = links("".join(reversed(anchors)))
    assert forward == backward
    assert forward == links("".join(anchors))


def test_empty_page_returns_empty_list():
    assert extract_pdf_links("", PAGE_URL) == []
    assert links("<p>No documents posted.</p>") == []


def test_rejects_invalid_arguments():
    with pytest.raises(TypeError):
        extract_pdf_links(b"<a href='a.pdf'>Agenda</a>", PAGE_URL)
    with pytest.raises(ValueError):
        extract_pdf_links("<a href='a.pdf'>Agenda</a>", "  ")
