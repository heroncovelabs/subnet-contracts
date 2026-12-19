"""Deterministic tests for the end-to-end static portal publish verifier.

Fixtures describe public records only; portals are built in ``tmp_path``.
"""
import json

import pytest

from subnet_contracts.sunlight.citizen_search_index import build_search_index, index_to_json
from subnet_contracts.sunlight.e2e_portal_publish_check import (
    CHECKS,
    NEUTRALITY_TERMS,
    load_portal_files,
    verify_portal_directory,
    verify_portal_publish,
)
from subnet_contracts.sunlight.portal_site import build_static_sunlight_portal


def _bundle():
    return {
        "title": "Sunlight Pilot",
        "base_url": "https://portal.example.org/sunlight",
        "generated_at": "2026-03-02T12:00:00Z",
        "jurisdictions": [
            {"id": "ny-town-tuxedo", "name": "Town of Tuxedo", "tier": "local"},
            {"id": "fed-ruleclock", "name": "RuleClock", "tier": "federal"},
        ],
        "records": [
            {
                "id": "tuxedo-agenda-2026-03",
                "jurisdiction_id": "ny-town-tuxedo",
                "title": "Town Board agenda; budget, roads & parks",
                "summary": "Regular meeting agenda.",
                "published_at": "2026-03-01T09:00:00-05:00",
                "source_name": "Town of Tuxedo Clerk",
                "source_url": "https://tuxedogov.example/agenda?id=1&page=2",
                "event_start": "2026-03-10T19:00:00-04:00",
                "event_end": "2026-03-10T21:00:00-04:00",
                "location": "Town Hall, Room 1 with a long description of the meeting room location",
            },
            {
                "id": "fr-2026-0001",
                "jurisdiction_id": "fed-ruleclock",
                "title": "Proposed rule <comment period>",
                "published_at": "2026-02-26T00:00:00Z",
                "source_name": "Federal Register",
                "source_url": "https://federalregister.example/d/2026-0001",
            },
        ],
    }


def _search_index_json():
    return index_to_json(
        build_search_index(
            [
                {
                    "kind": "agenda_item",
                    "id": "7.1",
                    "title": "Stormwater drainage easement",
                    "body": "Staff report on the drainage easement.",
                    "date": "2026-02-01",
                    "url": "https://records.example.gov/agendas/7.1",
                },
                {"kind": "federal_rule", "id": "2026-01234", "title": "Clean Water Act permit fees"},
            ]
        )
    )


@pytest.fixture
def portal(tmp_path):
    build_static_sunlight_portal(_bundle(), tmp_path)
    (tmp_path / "search-index.json").write_text(_search_index_json(), encoding="utf-8")
    return load_portal_files(tmp_path)


def _with(portal, name, content):
    files = dict(portal)
    files[name] = content
    return verify_portal_publish(files)


def _messages(report, check):
    return [f["message"] for f in report["findings"] if f["check"] == check]


ICS_OK = (
    "BEGIN:VCALENDAR\r\n"
    "VERSION:2.0\r\n"
    "PRODID:-//Example//EN\r\n"
    "BEGIN:VEVENT\r\n"
    "UID:a@example.org\r\n"
    "DTSTAMP:20260301T000000Z\r\n"
    "DTSTART:20260310T190000Z\r\n"
    "DTEND:20260310T210000Z\r\n"
    "SUMMARY:Budget hearing\\, Room 1\r\n"
    "END:VEVENT\r\n"
    "END:VCALENDAR\r\n"
)


def _ics(*event_lines, calendar_lines=("VERSION:2.0", "PRODID:-//Example//EN")):
    lines = ["BEGIN:VCALENDAR", *calendar_lines, "BEGIN:VEVENT", *event_lines, "END:VEVENT", "END:VCALENDAR"]
    return "\r\n".join(lines) + "\r\n"


def _ics_report(text):
    return verify_portal_publish({"index.html": "<p>ok</p>", "calendar.ics": text})


# --------------------------------------------------------------------------
# Happy paths


def test_built_portal_with_search_index_passes(tmp_path):
    build_static_sunlight_portal(_bundle(), tmp_path)
    (tmp_path / "search-index.json").write_text(_search_index_json(), encoding="utf-8")
    report = verify_portal_directory(tmp_path)
    assert report["findings"] == []
    assert report["ok"] is True
    assert report["checked"] == ["calendar.ics", "feed.atom", "feed.rss", "index.html", "search-index.json"]
    assert report["skipped"] == ["icon.svg", "manifest.webmanifest"]
    assert report["counts"] == {check: 0 for check in CHECKS}


def test_report_is_deterministic_and_json_serialisable(portal):
    portal = dict(portal, **{"index.html": "<p>a & b</p><script>x()</script>"})
    first = verify_portal_publish(portal)
    second = verify_portal_publish(dict(reversed(list(portal.items()))))
    assert first == second
    assert json.loads(json.dumps(first)) == first


def test_str_and_bytes_content_are_equivalent(portal):
    as_text = {name: data.decode("utf-8") for name, data in portal.items()}
    assert verify_portal_publish(as_text) == verify_portal_publish(portal)


def test_leading_bom_is_accepted():
    report = verify_portal_publish({"index.html": "\N{ZERO WIDTH NO-BREAK SPACE}<p>ok</p>".encode("utf-8")})
    assert report["ok"] is True


def test_nested_paths_are_checked(portal):
    files = dict(portal, **{"archive/2026/index.html": "<p>x</p></div>"})
    report = verify_portal_publish(files)
    assert [f["file"] for f in report["findings"]] == ["archive/2026/index.html"]


# --------------------------------------------------------------------------
# Required files and encoding


def test_missing_required_file_is_reported():
    report = verify_portal_publish({}, required_files=("index.html", "feed.atom"))
    assert [(f["file"], f["check"]) for f in report["findings"]] == [
        ("feed.atom", "missing_file"),
        ("index.html", "missing_file"),
    ]
    assert report["counts"]["missing_file"] == 2


def test_required_files_can_be_disabled():
    assert verify_portal_publish({}, required_files=())["ok"] is True


def test_invalid_utf8_is_reported():
    report = verify_portal_publish({"index.html": b"<p>\xff</p>"})
    assert _messages(report, "encoding")[0].startswith("not valid UTF-8")


@pytest.mark.parametrize(
    "kwargs",
    [
        {"files": [("index.html", "")]},
        {"files": {"index.html": 3}},
        {"files": {}, "required_files": "index.html"},
        {"files": {}, "neutrality_terms": "scandal"},
    ],
)
def test_bad_arguments_raise_type_error(kwargs):
    files = kwargs.pop("files")
    with pytest.raises(TypeError):
        verify_portal_publish(files, **kwargs)


def test_directory_must_exist(tmp_path):
    with pytest.raises(ValueError):
        verify_portal_directory(tmp_path / "missing")


# --------------------------------------------------------------------------
# HTML escaping


@pytest.mark.parametrize(
    "markup, expected",
    [
        ("<p>Tom <script>alert(1)</script></p>", "active content tag <script>"),
        ('<p><iframe src="https://x.example"></iframe></p>', "active content tag <iframe>"),
        ('<img src="a.png" onerror="alert(1)">', "event handler attribute 'onerror' on <img>"),
        ('<a href=" JaVaScript:alert(1)">x</a>', "unsafe URL in 'href' on <a>"),
        ('<a href="data:text/html,hi">x</a>', "unsafe URL in 'href' on <a>"),
        ("<p>a < b</p>", "unescaped '<' or '>' in text"),
        ("<p>a > b</p>", "unescaped '<' or '>' in text"),
        ("<p>roads & parks</p>", "bare '&'"),
        ('<a href="https://x.example/?a=1&b=2">x</a>', "bare '&'"),
        ("<p>&bogus;</p>", "unknown character reference '&bogus;'"),
        ("<div><p>x</div>", "unbalanced </div>"),
        ("<p>x</p></section>", "unbalanced </section>"),
        ("<main><p>x</p>", "unclosed <main>"),
    ],
)
def test_html_escaping_problems_are_reported(markup, expected):
    report = verify_portal_publish({"index.html": markup})
    assert any(message.startswith(expected) for message in _messages(report, "html_escaping")), report
    assert report["ok"] is False


def test_escaped_html_passes():
    markup = (
        "<!DOCTYPE html><html><head><meta charset=\"utf-8\"><style>.a>b{x:y}</style></head>"
        "<body><p>a &lt; b &amp;&amp; c &gt; d &middot; &#169; &#xA9;</p><br/>"
        '<a href="https://x.example/?a=1&amp;b=2">x</a><img src="i.svg" alt="logo"></body></html>'
    )
    assert verify_portal_publish({"index.html": markup})["ok"] is True


def test_html_findings_carry_line_numbers():
    report = verify_portal_publish({"index.html": "<p>ok</p>\n<p>bad & worse</p>\n"})
    assert [(f["line"], f["check"]) for f in report["findings"]] == [(2, "html_escaping")]


# --------------------------------------------------------------------------
# Feeds


def test_malformed_feed_xml_is_reported(portal):
    report = _with(portal, "feed.atom", portal["feed.atom"].replace(b"</feed>", b""))
    assert _messages(report, "feed_xml")[0].startswith("malformed XML")


def test_unescaped_ampersand_in_feed_is_malformed(portal):
    report = _with(portal, "feed.rss", portal["feed.rss"].replace(b"&amp;", b"&"))
    assert _messages(report, "feed_xml")[0].startswith("malformed XML")


def test_doctype_in_feed_is_rejected(portal):
    data = portal["feed.rss"].replace(b"<rss", b'<!DOCTYPE rss [<!ENTITY a "x">]>\n<rss', 1)
    report = _with(portal, "feed.rss", data)
    assert _messages(report, "feed_xml") == ["DOCTYPE or entity declarations are not allowed"]


ATOM_HEAD = '<feed xmlns="http://www.w3.org/2005/Atom">'


@pytest.mark.parametrize(
    "feed, expected",
    [
        ("<feed/>", "root element must be Atom <feed>"),
        (f"{ATOM_HEAD}<title>T</title><updated>2026-03-01T00:00:00Z</updated></feed>", "feed is missing <id>"),
        (f"{ATOM_HEAD}<id>i</id><title>T</title><updated>2026-03-01</updated></feed>", "feed <updated> must be"),
        (
            f"{ATOM_HEAD}<id>i</id><title>T</title><updated>2026-03-01T00:00:00Z</updated>"
            "<entry><title>E</title><updated>2026-03-01T00:00:00Z</updated></entry></feed>",
            "entry 0 is missing <id>",
        ),
        (
            f"{ATOM_HEAD}<id>i</id><title>T</title><updated>2026-03-01T00:00:00Z</updated>"
            "<entry><id>e</id><title>E</title><updated>2026-03-01T00:00:00Z</updated></entry></feed>",
            "entry 0 has no <author>",
        ),
        (
            f"{ATOM_HEAD}<id>i</id><title>T</title><updated>2026-03-01T00:00:00Z</updated><author><name>A</name>"
            "</author><entry><id>e</id><title>E</title><updated>2026-03-01T00:00:00Z</updated></entry>"
            "<entry><id>e</id><title>F</title><updated>2026-03-01T00:00:00Z</updated></entry></feed>",
            "entry 1 duplicates id 'e'",
        ),
        (
            f"{ATOM_HEAD}<id>i</id><title>T</title><updated>2026-03-01T00:00:00Z</updated><author><name>A</name>"
            '</author><entry><id>e</id><title>E</title><updated>2026-03-01T00:00:00Z</updated><link href="/x"/>'
            "</entry></feed>",
            "entry 0 link must be an absolute HTTP(S) URL",
        ),
    ],
)
def test_atom_structure_problems_are_reported(feed, expected):
    report = verify_portal_publish({"index.html": "<p>ok</p>", "feed.atom": feed})
    assert any(message.startswith(expected) for message in _messages(report, "feed_xml")), report


RSS_CHANNEL = "<title>T</title><link>https://x.example/</link><description>D</description>"


@pytest.mark.parametrize(
    "feed, expected",
    [
        ("<rss><channel/></rss>", 'root element must be <rss version="2.0">'),
        ('<rss version="2.0"></rss>', "rss must contain exactly one <channel>, found 0"),
        ('<rss version="2.0"><channel><title>T</title></channel></rss>', "channel is missing <link>"),
        (
            '<rss version="2.0"><channel><title>T</title><link>x</link><description>D</description></channel></rss>',
            "channel <link> must be an absolute HTTP(S) URL",
        ),
        (
            f'<rss version="2.0"><channel>{RSS_CHANNEL}<lastBuildDate>yesterday</lastBuildDate></channel></rss>',
            "channel <lastBuildDate> must be an RFC 822 date",
        ),
        (f'<rss version="2.0"><channel>{RSS_CHANNEL}<item/></channel></rss>', "item 0 needs a <title>"),
        (
            f'<rss version="2.0"><channel>{RSS_CHANNEL}<item><title>a</title><link>/a</link></item></channel></rss>',
            "item 0 <link> must be an absolute HTTP(S) URL",
        ),
        (
            f'<rss version="2.0"><channel>{RSS_CHANNEL}<item><title>a</title><guid>g</guid></item>'
            "<item><title>b</title><guid>g</guid></item></channel></rss>",
            "item 1 duplicates guid 'g'",
        ),
        (
            f'<rss version="2.0"><channel>{RSS_CHANNEL}<item><title>a</title><pubDate>2026-03-01</pubDate>'
            "</item></channel></rss>",
            "item 0 <pubDate> must be an RFC 822 date",
        ),
    ],
)
def test_rss_structure_problems_are_reported(feed, expected):
    report = verify_portal_publish({"index.html": "<p>ok</p>", "feed.rss": feed})
    assert any(message.startswith(expected) for message in _messages(report, "feed_xml")), report


# --------------------------------------------------------------------------
# iCalendar


def test_minimal_valid_calendar_passes():
    assert _ics_report(ICS_OK)["ok"] is True


def test_all_day_and_floating_events_pass():
    text = _ics("UID:a", "DTSTAMP:20260301T000000Z", "DTSTART;VALUE=DATE:20260310", "DTEND;VALUE=DATE:20260311")
    assert _ics_report(text)["ok"] is True
    text = _ics("UID:b", "DTSTAMP:20260301T000000Z", 'DTSTART;TZID="America/New_York":20260310T190000')
    assert _ics_report(text)["ok"] is True


def test_calendar_without_events_passes():
    text = "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Example//EN\r\nEND:VCALENDAR\r\n"
    assert _ics_report(text)["ok"] is True


def test_folded_lines_are_unfolded():
    text = ICS_OK.replace("SUMMARY:Budget hearing\\, Room 1", "SUMMARY:Budget hea\r\n ring\\, Room 1")
    assert _ics_report(text)["ok"] is True


@pytest.mark.parametrize(
    "text, expected",
    [
        (ICS_OK.replace("\r\n", "\n"), "calendar must end with CRLF"),
        (ICS_OK.replace("SUMMARY:Budget hearing", "SUMMARY:" + "x" * 80), "line exceeds 75 octets"),
        (" folded\r\n" + ICS_OK, "continuation line without a content line"),
        (ICS_OK.replace("END:VEVENT\r\n", "\r\nEND:VEVENT\r\n"), "empty content line"),
        (ICS_OK.replace("SUMMARY:", "SUMMARY"), "malformed content line"),
        (ICS_OK.replace("Budget hearing", "Budget\x07hearing"), "SUMMARY contains a control character"),
        (ICS_OK.replace("hearing\\,", "hearing,"), "SUMMARY: unescaped ','"),
        (ICS_OK.replace("hearing\\,", "hearing;"), "SUMMARY: unescaped ';'"),
        (ICS_OK.replace("hearing\\,", "hearing\\x"), "SUMMARY: invalid escape"),
        (ICS_OK.replace("VERSION:2.0", "VERSION:1.0"), "VCALENDAR must declare VERSION:2.0"),
        (ICS_OK.replace("PRODID:-//Example//EN\r\n", ""), "VCALENDAR must declare PRODID"),
        (ICS_OK.replace("END:VCALENDAR\r\n", ""), "BEGIN:VCALENDAR is never closed"),
        (ICS_OK.replace("END:VEVENT", "END:VTODO"), "END:VTODO does not close an open component"),
        (ICS_OK + ICS_OK, "expected exactly one VCALENDAR, found 2"),
        ("BEGIN:VEVENT\r\nEND:VEVENT\r\n", "BEGIN:VEVENT outside VCALENDAR"),
        ("VERSION:2.0\r\n" + ICS_OK, "VERSION outside VCALENDAR"),
    ],
)
def test_ics_format_problems_are_reported(text, expected):
    report = _ics_report(text)
    assert any(message.startswith(expected) for message in _messages(report, "ics")), report


@pytest.mark.parametrize(
    "event_lines, expected",
    [
        (("DTSTAMP:20260301T000000Z", "DTSTART:20260310T190000Z"), "VEVENT must have exactly one UID"),
        (("UID:a", "DTSTART:20260310T190000Z"), "VEVENT must have exactly one DTSTAMP"),
        (("UID:a", "DTSTAMP:20260301T000000Z"), "VEVENT must have exactly one DTSTART"),
        (("UID: ", "DTSTAMP:20260301T000000Z", "DTSTART:20260310"), "UID must not be empty"),
        (("UID:a", "DTSTAMP:20260301T000000", "DTSTART:20260310"), "DTSTAMP has an invalid value"),
        (("UID:a", "DTSTAMP:20260301T000000Z", "DTSTART:2026-03-10"), "DTSTART has an invalid value"),
        (("UID:a", "DTSTAMP:20260301T000000Z", "DTSTART:20260230T190000Z"), "DTSTART is not a real date/time"),
        (
            ("UID:a", "DTSTAMP:20260301T000000Z", "DTSTART:20260310T190000Z", "DTEND:20260310T180000Z"),
            "DTEND is before DTSTART",
        ),
        (
            ("UID:a", "DTSTAMP:20260301T000000Z", "DTSTART:20260310T190000Z", "DTEND:20260310T200000Z",
             "DURATION:PT1H"),
            "VEVENT must not have both DTEND and DURATION",
        ),
    ],
)
def test_ics_event_problems_are_reported(event_lines, expected):
    report = _ics_report(_ics(*event_lines))
    assert any(message.startswith(expected) for message in _messages(report, "ics")), report


def test_duplicate_uid_across_events_is_reported():
    event = "BEGIN:VEVENT\r\nUID:a\r\nDTSTAMP:20260301T000000Z\r\nDTSTART:20260310\r\nEND:VEVENT\r\n"
    text = "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//E//EN\r\n" + event + event + "END:VCALENDAR\r\n"
    assert _messages(_ics_report(text), "ics") == ["duplicate UID 'a'"]


def test_ics_line_length_counts_octets_not_characters():
    text = ICS_OK.replace("SUMMARY:Budget hearing\\, Room 1", "SUMMARY:" + "é" * 34)
    assert _messages(_ics_report(text), "ics") == ["line exceeds 75 octets"]


# --------------------------------------------------------------------------
# Search index


def _index_report(index):
    text = index if isinstance(index, str) else json.dumps(index)
    return verify_portal_publish({"index.html": "<p>ok</p>", "search_index.json": text})


def _index():
    return json.loads(_search_index_json())


def test_valid_search_index_passes():
    assert _index_report(_index())["ok"] is True


def _mutate(change):
    index = _index()
    change(index)
    return index


@pytest.mark.parametrize(
    "index, expected",
    [
        ("{not json", "invalid JSON"),
        ([], "must be a version 1 search index object"),
        (_mutate(lambda i: i.update(version=2)), "must be a version 1 search index object"),
        (_mutate(lambda i: i.update(postings=[])), "documents must be a list and postings an object"),
        (_mutate(lambda i: i["documents"].append("x")), "documents[2] must be an object"),
        (_mutate(lambda i: i["documents"][0].update(kind="memo")), "documents[0] has unknown kind 'memo'"),
        (_mutate(lambda i: i["documents"][0].update(id="")), "documents[0] must have a non-empty id"),
        (_mutate(lambda i: i["documents"][0].update(ref="agenda_item:9")), "documents[0] ref 'agenda_item:9'"),
        (_mutate(lambda i: i["documents"].append(dict(i["documents"][0]))), "documents[2] duplicates ref"),
        (_mutate(lambda i: i["documents"][0].update(title=" ")), "documents[0] must have a non-empty title"),
        (_mutate(lambda i: i["documents"][0].update(url="ftp://x")), "documents[0] url must be an absolute"),
        (_mutate(lambda i: i.update(postings=dict(reversed(i["postings"].items())))), "posting terms are not"),
        (_mutate(lambda i: i["postings"].update(zz=[[0, 1]], **{"Zz": [[0, 1]]})), "invalid term 'Zz'"),
        (_mutate(lambda i: i["postings"].update(zz=[])), "postings for 'zz' must be a non-empty list"),
        (_mutate(lambda i: i["postings"].update(zz=[[5, 1]])), "postings for 'zz' hold an invalid entry"),
        (_mutate(lambda i: i["postings"].update(zz=[[0, 0]])), "postings for 'zz' hold an invalid entry"),
        (_mutate(lambda i: i["postings"].update(zz=[[True, 1]])), "postings for 'zz' hold an invalid entry"),
        (_mutate(lambda i: i["postings"].update(zz=[[1, 1], [0, 1]])), "postings for 'zz' are not in document"),
    ],
)
def test_search_index_problems_are_reported(index, expected):
    report = _index_report(index)
    assert any(message.startswith(expected) for message in _messages(report, "search_index")), report


# --------------------------------------------------------------------------
# Neutrality


def test_default_terms_cover_editorial_and_partisan_wording():
    assert {"scandal", "republican", "democrat", "we urge", "vote for"} <= set(NEUTRALITY_TERMS)


@pytest.mark.parametrize(
    "name, content, expected",
    [
        ("index.html", "<p>This SHAMEFUL vote</p>", "'shameful'"),
        ("index.html", "<p>We\n  urge residents</p>", "'we urge'"),
        ("index.html", '<img src="a.png" alt="A scandal">', "'scandal'"),
        ("index.html", "<p>Sen. Smith (D-NY) sponsored</p>", "'(D-NY)'"),
        ("index.html", "<p>vote&nbsp;for</p>", "'vote for'"),
        ("feed.rss", '<rss version="2.0"><channel><title>Corrupt council</title><link>https://x.example/</link>'
         "<description>D</description></channel></rss>", "'corrupt'"),
        ("calendar.ics", ICS_OK.replace("Budget hearing", "Radical hearing"), "'radical'"),
        ("search-index.json", json.dumps(_mutate(lambda i: i["documents"][0].update(title="GOP plan"))), "'gop'"),
    ],
)
def test_non_neutral_wording_is_reported(name, content, expected):
    files = {"index.html": "<p>ok</p>", name: content}
    messages = _messages(verify_portal_publish(files), "neutrality")
    assert len(messages) == 1 and expected in messages[0], messages
    assert messages[0].endswith("publish record fields only")


def test_neutrality_matches_whole_words_only():
    markup = "<p>Liberalized permit rules; corruptible-free; non-radical; votes for parks</p>"
    assert verify_portal_publish({"index.html": markup})["ok"] is True


def test_neutrality_ignores_markup_and_styles():
    markup = '<div class="scandal"><style>.scandal{color:red}</style><p>Agenda</p></div>'
    assert verify_portal_publish({"index.html": markup})["ok"] is True


def test_custom_neutrality_terms_replace_defaults():
    files = {"index.html": "<p>A scandal on the agenda</p>"}
    custom = verify_portal_publish(files, neutrality_terms=("agenda",))
    assert _messages(custom, "neutrality") == ["non-neutral wording 'agenda': publish record fields only"]
    assert verify_portal_publish(files, neutrality_terms=())["ok"] is True


def test_built_portal_with_editorial_title_fails_neutrality(tmp_path):
    bundle = _bundle()
    bundle["records"][1]["summary"] = "An outrageous proposal."
    build_static_sunlight_portal(bundle, tmp_path)
    report = verify_portal_directory(tmp_path)
    assert report["ok"] is False
    assert {f["file"] for f in report["findings"]} == {"feed.atom", "feed.rss", "index.html"}
    assert {f["check"] for f in report["findings"]} == {"neutrality"}
