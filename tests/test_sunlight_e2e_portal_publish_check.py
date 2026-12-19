import json

import pytest

from subnet_contracts.sunlight.citizen_search_index import build_search_index, index_to_json
from subnet_contracts.sunlight.e2e_demo_runner import run_sunlight_demo
from subnet_contracts.sunlight.e2e_portal_publish_check import (
    ARTIFACT_KINDS,
    EDITORIAL_TERMS,
    REQUIRED_KINDS,
    check_portal_publish,
)

RECORDS = [
    {
        "kind": "agenda_item",
        "id": "7.1",
        "title": "Stormwater drainage easement",
        "body": "Staff report on the Main St & Elm Ave easement.",
        "date": "2026-03-10",
        "url": "https://records.example.gov/agenda/7.1",
    },
    {
        "kind": "resolution",
        "id": "R-2026-14",
        "title": "Resolution on the library roof",
        "body": "Council member called the delay a scandal.",
        "date": "2026-03-11",
    },
]

HTML = (
    "<!DOCTYPE html><html lang=\"en\"><head><meta charset=\"utf-8\"><title>Portal</title>"
    "<style>p{margin:0}</style></head><body><main><h1>Town Board</h1>"
    "<p>Main St &amp; Elm Ave &lt;draft&gt; &#169; &#x2014;</p>"
    "<p><a href=\"https://records.example.gov/a?x=1&amp;y=2\">Agenda</a><br><img src=\"a.png\" alt=\"\"/></p>"
    "</main></body></html>"
)

RSS = (
    '<?xml version="1.0" encoding="utf-8"?><rss version="2.0"><channel>'
    "<title>Town Board</title><link>https://portal.example.org/</link>"
    "<description>Public records</description>"
    "<lastBuildDate>Tue, 03 Mar 2026 15:00:00 GMT</lastBuildDate>"
    "<item><title>Item 7.1 added</title><guid>urn:a</guid>"
    "<pubDate>Tue, 03 Mar 2026 15:00:00 GMT</pubDate></item>"
    "<item><description>Item 7.2 removed</description><guid>urn:b</guid></item>"
    "</channel></rss>"
)

ATOM = (
    '<?xml version="1.0" encoding="utf-8"?><feed xmlns="http://www.w3.org/2005/Atom">'
    "<title>Town Board</title><id>urn:feed</id><updated>2026-03-03T15:00:00Z</updated>"
    "<entry><id>urn:a</id><title>Item 7.1 added</title><updated>2026-03-03T15:00:00+01:00</updated></entry>"
    "</feed>"
)

ICS_LINES = [
    "BEGIN:VCALENDAR",
    "VERSION:2.0",
    "PRODID:-//Sunlight//Test//EN",
    "BEGIN:VEVENT",
    "UID:a@example",
    "DTSTAMP:20260304T000000Z",
    "DTSTART:20260310T230000Z",
    "DTEND:20260311T010000Z",
    "SUMMARY:Town Board meeting\\; regular session",
    "LOCATION:Town Hall\\, 1 Temple Drive",
    "DESCRIPTION:Line one\\nLine two with a backslash \\\\ and a very long tail th",
    " at is folded",
    "END:VEVENT",
    "BEGIN:VEVENT",
    "UID:b@example",
    "DTSTAMP:20260304T000000Z",
    "DTSTART;VALUE=DATE:20260414",
    "SUMMARY:Comment deadline",
    "END:VEVENT",
    "END:VCALENDAR",
]


def ics(lines):
    return "\r\n".join(lines) + "\r\n"


def build(**overrides):
    artifacts = {
        "index.html": HTML,
        "feed.rss": RSS,
        "feed.atom": ATOM,
        "hearings.ics": ics(ICS_LINES),
        "search-index.json": index_to_json(build_search_index(RECORDS)),
    }
    artifacts.update(overrides)
    return {name: content for name, content in artifacts.items() if content is not None}


def codes(report, check=None):
    return [f["code"] for f in report["findings"] if check is None or f["check"] == check]


# --------------------------------------------------------------------------- happy paths


def test_clean_build_passes():
    report = check_portal_publish(build(), records=RECORDS)
    assert report["ok"] is True
    assert report["findings"] == []
    assert report["summary"] == {}
    assert [a["name"] for a in report["artifacts"]] == sorted(build())
    assert {a["kind"] for a in report["artifacts"]} == set(REQUIRED_KINDS)
    assert all(a["ok"] for a in report["artifacts"])


def test_demo_pipeline_artifacts_pass_end_to_end():
    artifacts = dict(run_sunlight_demo()["artifacts"])
    artifacts["search-index.json"] = index_to_json(build_search_index(RECORDS))
    report = check_portal_publish(artifacts, records=RECORDS)
    assert report["findings"] == []
    assert report["ok"] is True


def test_bytes_content_is_decoded():
    artifacts = {name: text.encode("utf-8") for name, text in build().items()}
    assert check_portal_publish(artifacts, records=RECORDS)["ok"] is True


def test_report_is_deterministic_and_json_compatible():
    artifacts = build(**{"index.html": "<p>a & b", "notes.txt": "This is outrageous."})
    first = check_portal_publish(artifacts)
    second = check_portal_publish(dict(reversed(list(artifacts.items()))))
    assert first == second
    assert json.loads(json.dumps(first)) == first


def test_public_constants():
    assert set(REQUIRED_KINDS) <= set(ARTIFACT_KINDS)
    assert list(EDITORIAL_TERMS) == sorted(EDITORIAL_TERMS)


# --------------------------------------------------------------------------- publish


def test_missing_required_kinds_are_reported():
    report = check_portal_publish({"index.html": HTML})
    missing = [f["message"] for f in report["findings"] if f["code"] == "missing_artifact"]
    assert missing == [
        "build has no feed artifact",
        "build has no ics artifact",
        "build has no search_index artifact",
    ]
    assert report["ok"] is False


def test_required_kinds_can_be_narrowed():
    assert check_portal_publish({"index.html": HTML}, required_kinds=["html"])["ok"] is True
    assert check_portal_publish({"index.html": HTML}, required_kinds=())["ok"] is True


def test_unsupported_and_undecodable_artifacts():
    report = check_portal_publish(build(**{"logo.png": b"\x89PNG", "bad.html": b"\xff\xfe"}))
    by_artifact = {f["artifact"]: f["code"] for f in report["findings"]}
    assert by_artifact == {"bad.html": "invalid_utf8", "logo.png": "unsupported_artifact"}


def test_extension_matching_is_case_insensitive():
    report = check_portal_publish({"INDEX.HTM": HTML}, required_kinds=["html"])
    assert report["artifacts"] == [{"name": "INDEX.HTM", "kind": "html", "ok": True}]


@pytest.mark.parametrize(
    "kwargs, error",
    [
        ({"artifacts": []}, TypeError),
        ({"artifacts": {}}, ValueError),
        ({"artifacts": {"a.html": 3}}, TypeError),
        ({"artifacts": {1: "x"}}, TypeError),
        ({"artifacts": {"a.html": HTML}, "records": "abc"}, TypeError),
        ({"artifacts": {"a.html": HTML}, "records": [1]}, TypeError),
        ({"artifacts": {"a.html": HTML}, "required_kinds": ["pdf"]}, ValueError),
    ],
)
def test_invalid_arguments_raise(kwargs, error):
    with pytest.raises(error):
        check_portal_publish(**kwargs)


# --------------------------------------------------------------------------- HTML escaping


def html_codes(body, doctype=True):
    page = ("<!DOCTYPE html>" if doctype else "") + f"<html><body>{body}</body></html>"
    return codes(check_portal_publish({"p.html": page}, required_kinds=()), "html_escaping")


def test_html_clean_body_has_no_findings():
    assert html_codes("<p>Fees &amp; charges &lt; $5</p>") == []


@pytest.mark.parametrize(
    "body, code",
    [
        ("<p>Fees & charges</p>", "unescaped_ampersand"),
        ('<a href="/a?x=1&y=2">x</a>', "unescaped_ampersand"),
        ("<p>a < b</p>", "unescaped_markup"),
        ("<p>&bogus;</p>", "unknown_entity"),
        ("<p>Title <b>bold</p>", "unbalanced_markup"),
        ("<p>text</p></div>", "unbalanced_markup"),
        ("<script>alert(1)</script>", "active_content"),
        ("<iframe src=\"https://x\"></iframe>", "active_content"),
        ('<img src="x" onerror="alert(1)">', "active_content"),
        ('<a href=" JavaScript:alert(1)">x</a>', "active_content"),
    ],
)
def test_html_escaping_failures(body, code):
    assert code in html_codes(body)


def test_html_unclosed_element_reports_line():
    report = check_portal_publish({"p.html": "<!DOCTYPE html>\n<html>\n<body><div>\n</body></html>"}, required_kinds=())
    messages = [f["message"] for f in report["findings"]]
    assert messages == ["line 3: <div> is never closed"]


def test_html_missing_doctype():
    assert html_codes("<p>x</p>", doctype=False) == ["missing_doctype"]


def test_html_void_and_self_closing_elements_are_balanced():
    assert html_codes('<p>a<br>b<br/><img src="a.png" alt=""><hr></p>') == []


def test_html_style_content_is_not_text():
    assert html_codes("<style>a>b{color:red}</style><p>x</p>") == []


# --------------------------------------------------------------------------- feeds


def feed_codes(name, text):
    return codes(check_portal_publish({name: text}, required_kinds=()), "feed_xml")


def test_feed_parse_error():
    assert feed_codes("feed.rss", "<rss version=\"2.0\"><channel>") == ["xml_parse_error"]
    assert feed_codes("feed.rss", "<rss version=\"2.0\"><channel><title>A & B</title></channel></rss>") == [
        "xml_parse_error"
    ]


def test_feed_doctype_is_rejected():
    text = '<?xml version="1.0"?><!DOCTYPE rss [<!ENTITY a "aaaa">]><rss version="2.0"/>'
    assert feed_codes("feed.rss", text) == ["doctype_not_allowed"]


def test_feed_unknown_root():
    assert feed_codes("feed.xml", "<html/>") == ["unknown_feed_root"]


def test_rss_structure_failures():
    text = (
        '<rss version="0.91"><channel><title>T</title><link>https://x/</link>'
        "<lastBuildDate>yesterday</lastBuildDate>"
        "<item><guid>g</guid></item><item><title>x</title><guid>g</guid>"
        "<pubDate>not a date</pubDate></item></channel></rss>"
    )
    assert feed_codes("feed.rss", text) == [
        "invalid_feed",
        "missing_element",
        "invalid_date",
        "missing_element",
        "duplicate_id",
        "invalid_date",
    ]


def test_rss_requires_single_channel():
    assert feed_codes("feed.rss", '<rss version="2.0"></rss>') == ["invalid_feed"]


def test_atom_structure_failures():
    text = (
        '<feed xmlns="http://www.w3.org/2005/Atom"><title>T</title><updated>2026-03-03</updated>'
        "<entry><id>a</id><title>x</title><updated>2026-03-03T15:00:00Z</updated></entry>"
        "<entry><id>a</id><updated>2026-02-30T15:00:00Z</updated></entry></feed>"
    )
    assert feed_codes("feed.atom", text) == [
        "missing_element",
        "invalid_date",
        "missing_element",
        "duplicate_id",
        "invalid_date",
    ]


def test_atom_without_namespace_is_unknown():
    assert feed_codes("feed.atom", "<feed><id>a</id></feed>") == ["unknown_feed_root"]


# --------------------------------------------------------------------------- iCalendar


def ics_codes(text):
    return codes(check_portal_publish({"cal.ics": text}, required_kinds=()), "ics")


def replace_line(prefix, *replacement):
    """Replace the first line starting with ``prefix`` by ``replacement``."""
    index = next(i for i, line in enumerate(ICS_LINES) if line.startswith(prefix))
    return ICS_LINES[:index] + list(replacement) + ICS_LINES[index + 1 :]


def test_ics_clean_calendar():
    assert ics_codes(ics(ICS_LINES)) == []


def test_ics_bare_line_feeds_and_missing_final_crlf():
    assert ics_codes("\n".join(ICS_LINES) + "\n") == ["bare_line_break"]
    assert ics_codes("\r\n".join(ICS_LINES)) == ["missing_final_crlf"]


def test_ics_line_length_counts_octets():
    assert ics_codes(ics(replace_line("SUMMARY", "SUMMARY:" + "a" * 67))) == []
    assert ics_codes(ics(replace_line("SUMMARY", "SUMMARY:" + "a" * 68))) == ["line_too_long"]
    assert ics_codes(ics(replace_line("SUMMARY", "SUMMARY:" + "é" * 34))) == ["line_too_long"]


@pytest.mark.parametrize(
    "lines, expected",
    [
        (replace_line("SUMMARY", "SUMMARY:Meeting, regular"), ["unescaped_text"]),
        (replace_line("SUMMARY", "SUMMARY:Meeting; regular"), ["unescaped_text"]),
        (replace_line("SUMMARY", "SUMMARY:Bad \\x escape"), ["invalid_text_escape"]),
        (replace_line("SUMMARY", "not a content line"), ["malformed_line"]),
        (replace_line("SUMMARY", "SUMMARY:Bell\x07"), ["control_character"]),
        (replace_line("UID:b", "UID:a@example"), ["duplicate_uid"]),
        (replace_line("UID:b"), ["missing_property"]),
        (replace_line("DTSTAMP:20260304T000000Z", "DTSTAMP:20260304T000000"), ["invalid_value"]),
        (replace_line("DTSTART:2026", "DTSTART:20261310T230000Z"), ["invalid_value"]),
        (replace_line("DTSTART;VALUE=DATE", "DTSTART;VALUE=DATE:20260414T000000Z"), ["invalid_value"]),
        (replace_line("DTEND", "DTEND:20260311T010000Z", "DURATION:PT2H"), ["invalid_value"]),
        (replace_line("VERSION", "VERSION:1.0"), ["invalid_value"]),
        (replace_line("PRODID"), ["missing_property"]),
        (ICS_LINES[:-1], ["unbalanced_component"]),
        (ICS_LINES[:-2] + ["END:VTODO", "END:VCALENDAR"], ["unbalanced_component"]),
        (ICS_LINES + ["BEGIN:VEVENT"], ["content_after_end"]),
        (["VERSION:2.0"] + ICS_LINES, ["missing_vcalendar"]),
    ],
)
def test_ics_failures(lines, expected):
    assert ics_codes(ics(lines)) == expected


def test_ics_empty_calendar():
    assert ics_codes("") == ["missing_vcalendar"]


def test_ics_quoted_parameter_values_are_accepted():
    lines = replace_line("DTSTART:2026", 'DTSTART;TZID="America/New_York":20260310T190000')
    assert ics_codes(ics(lines)) == []


# --------------------------------------------------------------------------- search index


def index_codes(index, records=None):
    text = index if isinstance(index, str) else json.dumps(index)
    report = check_portal_publish({"search-index.json": text}, records=records, required_kinds=())
    return codes(report, "search_index")


def built_index():
    return build_search_index(RECORDS)


def test_index_matches_records():
    assert index_codes(built_index(), records=RECORDS) == []
    assert index_codes(built_index()) == []


def test_index_mismatch_with_records():
    stale = build_search_index(RECORDS[:1])
    assert index_codes(stale, records=RECORDS) == ["index_mismatch"]


def test_index_parse_and_shape_errors():
    assert index_codes("{not json") == ["json_parse_error"]
    assert index_codes([]) == ["invalid_index"]
    assert index_codes({"version": 1}) == ["invalid_index"]
    index = built_index()
    index["version"] = 2
    assert index_codes(index) == ["invalid_index"]


def test_index_document_errors():
    index = built_index()
    index["documents"][0]["ref"] = "agenda_item:9"
    index["documents"][1]["kind"] = "memo"
    index["documents"].append(dict(index["documents"][0]))
    index["documents"].append("x")
    assert index_codes(index) == [
        "invalid_document",  # documents[0] ref does not match its id
        "invalid_document",  # documents[1] kind is unknown
        "invalid_document",  # documents[1] ref no longer matches its kind
        "invalid_document",  # documents[2] copies the bad ref
        "duplicate_document",
        "invalid_document",
    ]


def test_index_document_requires_title_and_id():
    index = built_index()
    index["documents"][0]["title"] = ""
    index["documents"][0]["id"] = None
    assert index_codes(index) == ["invalid_document", "invalid_document", "invalid_document"]


def test_index_posting_errors():
    index = built_index()
    postings = index["postings"]
    first, second, third = list(postings)[:3]
    postings[first] = [[5, 1]]
    postings[second] = [[0, 0]]
    postings[third] = [[1, 1], [0, 1]]
    postings["zzz"] = []
    postings["zzzz"] = [[0, True]]
    assert index_codes(index) == [
        "dangling_posting",
        "invalid_posting",
        "invalid_posting",
        "invalid_posting",
        "invalid_posting",
    ]


def test_index_unsorted_terms():
    index = built_index()
    index["postings"] = dict(reversed(list(index["postings"].items())))
    assert index_codes(index) == ["unsorted_terms"]


# --------------------------------------------------------------------------- neutrality


def neutrality(artifacts, records=None):
    report = check_portal_publish(artifacts, records=records, required_kinds=())
    return [f["message"] for f in report["findings"] if f["check"] == "neutrality"]


def test_neutral_text_passes():
    assert neutrality({"b.txt": "Item 7.1 was added to the agenda."}) == []


def test_editorial_language_is_flagged_once_per_term():
    text = "This SHOCKING vote was shocking. You  should\ncall your representative."
    assert neutrality({"b.txt": text}) == [
        "'shocking' is not record text",
        "'you should' is not record text",
        "'call your' is not record text",
    ]


def test_editorial_terms_match_whole_words_only():
    assert neutrality({"b.txt": "The outrageously long agenda; uncorrupted files; absurdity."}) == []


def test_record_quotations_are_allowed():
    text = "Resolution R-2026-14: Council member called the delay a scandal."
    assert neutrality({"b.txt": text}) == ["'scandal' is not record text"]
    assert neutrality({"b.txt": text}, records=RECORDS) == []
    assert neutrality({"b.txt": text + " Shameful."}, records=RECORDS) == ["'shameful' is not record text"]


def test_neutrality_checks_every_artifact_kind():
    page = HTML.replace("Town Board", "Corrupt Town Board")
    rss = RSS.replace("Item 7.1 added", "Item 7.1 rammed through")
    atom = ATOM.replace("Item 7.1 added", "Vote no on item 7.1")
    cal = ics(replace_line("SUMMARY", "SUMMARY:Disgraceful meeting"))
    index = build_search_index([dict(RECORDS[0], title="Wasteful drainage easement")])
    findings = check_portal_publish(
        {
            "index.html": page,
            "feed.rss": rss,
            "feed.atom": atom,
            "hearings.ics": cal,
            "search-index.json": index_to_json(index),
        }
    )["findings"]
    assert {(f["artifact"], f["message"]) for f in findings if f["check"] == "neutrality"} == {
        ("index.html", "'corrupt' is not record text"),
        ("feed.rss", "'rammed through' is not record text"),
        ("feed.atom", "'vote no' is not record text"),
        ("hearings.ics", "'disgraceful' is not record text"),
        ("search-index.json", "'wasteful' is not record text"),
    }


def test_html_markup_and_style_are_not_neutrality_text():
    page = '<!DOCTYPE html><html><head><style>.outrage{}</style></head><body class="scandal"><p>x</p></body></html>'
    assert neutrality({"p.html": page}) == []


def test_summary_counts_by_check():
    report = check_portal_publish(build(**{"index.html": "<p>a & b</p>", "notes.txt": "Ridiculous."}))
    assert report["summary"] == {"html_escaping": 2, "neutrality": 1}
    assert report["ok"] is False
    flags = {a["name"]: a["ok"] for a in report["artifacts"]}
    assert flags["index.html"] is False and flags["notes.txt"] is False and flags["feed.rss"] is True
