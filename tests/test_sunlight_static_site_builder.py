"""Deterministic tests for the Sunlight static HTML civic portal builder.

Fixtures describe public bodies and public records only; no personal names or
individual-level data are used.
"""
import hashlib

import pytest

from subnet_contracts.sunlight.pilot_roster import PILOT_JURISDICTIONS
from subnet_contracts.sunlight.static_site_builder import build_static_site, normalize_record


def _digest(label):
    return hashlib.sha256(label.encode("utf-8")).hexdigest()


def _record(record_id, jurisdiction_id="state-ny", **fields):
    record = {
        "jurisdiction_id": jurisdiction_id,
        "record_id": record_id,
        "record_type": "agenda",
        "title": f"Agenda {record_id}",
        "source_url": f"https://example.gov/records/{record_id}.pdf",
        "sha256": _digest(record_id),
        "date": "2026-03-01",
    }
    record.update(fields)
    return record


def _records():
    return [
        _record("ny-a1", date="2026-01-15"),
        _record("ny-a2", date="2026-02-20", record_type="minutes", title="Minutes of the regular session"),
        _record("sc-b1", jurisdiction_id="sc-town-bluffton"),
        _record("fl-c1", jurisdiction_id="state-fl"),
        _record("wy-d1", jurisdiction_id="wy-county-teton"),
        _record("fr-e1", jurisdiction_id="fed-ruleclock", record_type="proposed_rule"),
    ]


# --- normalize_record --------------------------------------------------------


def test_normalize_record_canonical_form():
    record = _record("ny-a1", title="  Budget   hearing\nnotice ", sha256=_digest("x").upper())
    assert normalize_record(record) == {
        "date": "2026-03-01",
        "jurisdiction_id": "state-ny",
        "record_id": "ny-a1",
        "record_type": "agenda",
        "sha256": _digest("x"),
        "source_url": "https://example.gov/records/ny-a1.pdf",
        "title": "Budget hearing notice",
    }


def test_normalize_record_date_optional():
    record = _record("ny-a1")
    del record["date"]
    assert normalize_record(record)["date"] == ""
    assert normalize_record(_record("ny-a1", date=None))["date"] == ""


def test_normalize_record_accepts_http_source():
    assert normalize_record(_record("x", source_url="http://example.gov/a"))["source_url"] == "http://example.gov/a"


@pytest.mark.parametrize(
    "field, value",
    [
        ("jurisdiction_id", None),
        ("record_id", 7),
        ("title", None),
        ("record_type", ["agenda"]),
        ("source_url", None),
        ("sha256", b"00"),
        ("date", 20260301),
    ],
)
def test_normalize_record_type_errors(field, value):
    with pytest.raises(TypeError):
        normalize_record({**_record("ny-a1"), field: value})


@pytest.mark.parametrize(
    "field, value",
    [
        ("title", "   "),
        ("record_type", ""),
        ("record_id", "has space"),
        ("record_id", "-leading"),
        ("sha256", "abc123"),
        ("sha256", "g" * 64),
        ("source_url", "ftp://example.gov/a"),
        ("source_url", "/relative/path"),
        ("source_url", "https://"),
        ("source_url", "https://example.gov/a b"),
        ("date", "2026-02-30"),
        ("date", "March 1, 2026"),
    ],
)
def test_normalize_record_value_errors(field, value):
    with pytest.raises(ValueError):
        normalize_record({**_record("ny-a1"), field: value})


def test_normalize_record_rejects_unknown_jurisdiction():
    with pytest.raises(KeyError):
        normalize_record(_record("x", jurisdiction_id="ca-city-somewhere"))


def test_normalize_record_rejects_non_mapping():
    with pytest.raises(TypeError):
        normalize_record([("record_id", "x")])


# --- build_static_site ---------------------------------------------------------


def test_site_file_set_covers_every_roster_jurisdiction():
    files = build_static_site(_records())
    expected = {"index.html", "SHA256SUMS"} | {
        f"jurisdictions/{j.jurisdiction_id}.html" for j in PILOT_JURISDICTIONS
    }
    assert set(files) == expected
    assert list(files) == sorted(files)


def test_site_is_deterministic_and_order_independent():
    first = build_static_site(_records(), generated_at="2026-12-01")
    second = build_static_site(list(reversed(_records())), generated_at="2026-12-01")
    assert first == second


def test_index_groups_tiers_and_counts_records():
    index = build_static_site(_records())["index.html"]
    assert index.startswith("<!DOCTYPE html>\n")
    assert index.index("<h2>Local and County</h2>") < index.index("<h2>State</h2>") < index.index("<h2>Federal</h2>")
    assert '<li><a href="jurisdictions/state-ny.html">State of New York (NY)</a> (2 records)</li>' in index
    assert '<li><a href="jurisdictions/state-fl.html">State of Florida (FL)</a> (1 record)</li>' in index
    assert '<li><a href="jurisdictions/state-wy.html">State of Wyoming (WY)</a> (0 records)</li>' in index
    assert (
        '<li><a href="jurisdictions/fed-ruleclock.html">RuleClock (Federal Register / Regulations.gov)</a>'
        " (1 record)</li>"
    ) in index


def test_jurisdiction_page_lists_source_url_and_digest():
    page = build_static_site(_records())["jurisdictions/sc-town-bluffton.html"]
    url = "https://example.gov/records/sc-b1.pdf"
    assert "<h1>Town of Bluffton (SC)</h1>" in page
    assert (
        '<tr id="sc-b1"><td>2026-03-01</td><td>agenda</td><td>Agenda sc-b1</td>'
        f'<td><a href="{url}">{url}</a></td><td><code>{_digest("sc-b1")}</code></td></tr>'
    ) in page
    assert '<a href="../index.html">All jurisdictions</a>' in page


def test_jurisdiction_page_orders_newest_first_undated_last():
    records = [
        _record("b", date="2026-01-01"),
        _record("a", date="2026-01-01"),
        _record("c", date=None),
        _record("d", date="2026-05-01"),
    ]
    page = build_static_site(records)["jurisdictions/state-ny.html"]
    positions = [page.index(f'<tr id="{rid}">') for rid in ("d", "a", "b", "c")]
    assert positions == sorted(positions)


def test_empty_jurisdiction_page():
    page = build_static_site([])["jurisdictions/cd-wy-al.html"]
    assert "<p>No records.</p>" in page
    assert "<table>" not in page


def test_html_is_escaped():
    record = _record(
        "x1",
        title='<script>alert("x")</script> & more',
        source_url="https://example.gov/doc?a=1&b=<2>",
    )
    files = build_static_site([record], site_title="Records <Portal>")
    page = files["jurisdictions/state-ny.html"]
    assert "<script>" not in page
    assert "&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt; &amp; more" in page
    assert 'href="https://example.gov/doc?a=1&amp;b=&lt;2&gt;"' in page
    assert "<title>Records &lt;Portal&gt;</title>" in files["index.html"]


def test_generated_at_footer():
    with_stamp = build_static_site([], generated_at="2026-12-01")
    assert "<footer>\n<p>Generated 2026-12-01.</p>\n</footer>" in with_stamp["index.html"]
    without_stamp = build_static_site([])
    assert all("<footer>" not in text for path, text in without_stamp.items() if path.endswith(".html"))


def test_sha256sums_match_html_files():
    files = build_static_site(_records())
    lines = files["SHA256SUMS"].splitlines()
    html_paths = sorted(path for path in files if path.endswith(".html"))
    assert [line.split("  ", 1)[1] for line in lines] == html_paths
    for line in lines:
        digest, path = line.split("  ", 1)
        assert digest == hashlib.sha256(files[path].encode("utf-8")).hexdigest()


def test_no_commentary_only_record_fields():
    page = build_static_site([_record("ny-a1")])["jurisdictions/state-ny.html"]
    body = page.split("<tbody>")[1].split("</tbody>")[0]
    assert body.count("<td>") == 5


def test_duplicate_record_id_within_jurisdiction_rejected():
    with pytest.raises(ValueError, match="duplicate record_id"):
        build_static_site([_record("dup"), _record("dup", title="Other")])


def test_same_record_id_allowed_across_jurisdictions():
    files = build_static_site([_record("r1"), _record("r1", jurisdiction_id="state-sc")])
    assert '<tr id="r1">' in files["jurisdictions/state-ny.html"]
    assert '<tr id="r1">' in files["jurisdictions/state-sc.html"]


@pytest.mark.parametrize("records", ["records", b"records", {"record_id": "x"}, 42, None])
def test_records_must_be_iterable_of_mappings(records):
    with pytest.raises(TypeError):
        build_static_site(records)


def test_invalid_site_options():
    with pytest.raises(ValueError):
        build_static_site([], site_title=" ")
    with pytest.raises(ValueError):
        build_static_site([], generated_at="yesterday")
    with pytest.raises(TypeError):
        build_static_site([], site_title=None)
