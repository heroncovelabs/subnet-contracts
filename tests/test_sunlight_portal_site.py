import copy
import hashlib
import json
import re
import xml.etree.ElementTree as ET

import pytest

from subnet_contracts.sunlight.portal_site import (
    DIMENSIONS,
    OUTPUT_FILES,
    TIERS,
    build_static_sunlight_portal,
)

ATOM = "{http://www.w3.org/2005/Atom}"


def _bundle():
    return {
        "title": "Sunlight Pilot",
        "base_url": "https://portal.example.org/sunlight",
        "generated_at": "2026-03-02T12:00:00Z",
        "jurisdictions": [
            {
                "id": "ny-town-tuxedo",
                "name": "Town of Tuxedo",
                "tier": "local",
                "accessibility": {name: 0.8 for name in DIMENSIONS},
            },
            {
                "id": "ny-county-suffolk",
                "name": "Suffolk County",
                "tier": "county",
                "accessibility": {"timeliness": 0.5, "completeness": None},
            },
            {
                "id": "state-ny",
                "name": "State of New York",
                "tier": "state",
                "accessibility": {name: 0.8 for name in DIMENSIONS},
            },
            {"id": "fed-ruleclock", "name": "RuleClock", "tier": "federal", "party": "Partisan Label"},
        ],
        "records": [
            {
                "id": "tuxedo-agenda-2026-03",
                "jurisdiction_id": "ny-town-tuxedo",
                "title": "Town Board agenda",
                "summary": "Regular meeting agenda.",
                "published_at": "2026-03-01T09:00:00-05:00",
                "source_name": "Town of Tuxedo Clerk",
                "source_url": "https://tuxedogov.example/agenda?id=1&page=2",
                "event_start": "2026-03-10T19:00:00-04:00",
                "event_end": "2026-03-10T21:00:00-04:00",
                "location": "Town Hall, Room 1",
            },
            {
                "id": "suffolk-levy",
                "jurisdiction_id": "ny-county-suffolk",
                "title": "Tax levy notice",
                "published_at": "2026-02-27T00:00:00Z",
                "source_name": "Suffolk County Legislature",
                "source_url": "https://suffolk.example/levy",
            },
            {
                "id": "ny-bill-s100",
                "jurisdiction_id": "state-ny",
                "title": "Senate Bill S100",
                "published_at": "2026-02-28T00:00:00Z",
                "source_name": "NY Senate",
                "source_url": "https://nysenate.example/s100",
            },
            {
                "id": "fr-2026-0001",
                "jurisdiction_id": "fed-ruleclock",
                "title": "Proposed rule <comment period>",
                "published_at": "2026-02-26T00:00:00Z",
                "source_name": "Federal Register",
                "source_url": "https://federalregister.example/d/2026-0001",
                "event_start": "2026-04-01T14:00:00Z",
            },
        ],
    }


def _read(path, name):
    return (path / name).read_text(encoding="utf-8")


def test_writes_every_file_with_matching_hashes(tmp_path):
    result = build_static_sunlight_portal(_bundle(), tmp_path / "site")
    site = tmp_path / "site"
    assert sorted(result["files"]) == sorted(OUTPUT_FILES)
    for name, digest in result["files"].items():
        assert hashlib.sha256((site / name).read_bytes()).hexdigest() == digest
    assert result["record_count"] == 4
    assert result["event_count"] == 2
    assert result["tier_counts"] == {"local": 1, "county": 1, "state": 1, "federal": 1}
    json.dumps(result)


def test_output_is_deterministic(tmp_path):
    first = build_static_sunlight_portal(_bundle(), tmp_path / "a")
    second = build_static_sunlight_portal(_bundle(), tmp_path / "b")
    assert first["files"] == second["files"]


def test_record_input_order_does_not_change_output(tmp_path):
    bundle = _bundle()
    reordered = copy.deepcopy(bundle)
    reordered["records"].reverse()
    assert (
        build_static_sunlight_portal(bundle, tmp_path / "a")["files"]
        == build_static_sunlight_portal(reordered, tmp_path / "b")["files"]
    )


def test_html_has_tabs_for_every_tier_and_is_responsive(tmp_path):
    build_static_sunlight_portal(_bundle(), tmp_path)
    page = _read(tmp_path, "index.html")
    assert page.startswith("<!DOCTYPE html>")
    assert 'name="viewport"' in page and "@media" in page
    for tab, label in (("all", "All (4)"), ("local", "Local (1)"), ("county", "County (1)"),
                       ("state", "State (1)"), ("federal", "Federal (1)")):
        assert f'id="tab-{tab}"' in page
        assert f'<label for="tab-{tab}">{label}</label>' in page
    for tier in TIERS:
        assert f'#tab-{tier}:checked~main [data-tier]:not([data-tier="{tier}"]){{display:none}}' in page
    assert page.count('class="record"') == 4
    assert '<link rel="manifest" href="manifest.webmanifest">' in page


def test_html_records_sorted_newest_first_with_citations(tmp_path):
    build_static_sunlight_portal(_bundle(), tmp_path)
    page = _read(tmp_path, "index.html")
    order = re.findall(r'id="record-([^"]+)"', page)
    assert order == ["tuxedo-agenda-2026-03", "ny-bill-s100", "suffolk-levy", "fr-2026-0001"]
    assert (
        'Official source: <cite><a href="https://tuxedogov.example/agenda?id=1&amp;page=2" '
        'rel="noopener noreferrer">Town of Tuxedo Clerk</a></cite>'
    ) in page
    assert "2026-03-01 14:00 UTC" in page
    assert "Town Hall, Room 1" in page


def test_html_escapes_all_untrusted_text(tmp_path):
    bundle = _bundle()
    bundle["title"] = 'Portal <script>alert("x")</script>'
    bundle["records"][0]["summary"] = "<img src=x onerror=alert(1)> & 'quoted'"
    bundle["jurisdictions"][0]["name"] = 'Town "<b>"'
    build_static_sunlight_portal(bundle, tmp_path)
    page = _read(tmp_path, "index.html")
    assert "<script" not in page
    assert "<img" not in page
    assert "&lt;img src=x onerror=alert(1)&gt; &amp; &#x27;quoted&#x27;" in page
    assert "Town &quot;&lt;b&gt;&quot;" in page
    assert "&lt;comment period&gt;" in page


def test_no_external_assets_or_scripts(tmp_path):
    build_static_sunlight_portal(_bundle(), tmp_path)
    page = _read(tmp_path, "index.html")
    assert "<script" not in page
    assert not re.search(r'<(?:link|img|script|iframe)[^>]+(?:src|href)="(?:https?:)?//', page)
    assert "@import" not in page and "url(" not in page
    assert "default-src 'none'" in page
    manifest = json.loads(_read(tmp_path, "manifest.webmanifest"))
    assert all("//" not in icon["src"] for icon in manifest["icons"])


def test_no_partisan_fields_or_commentary(tmp_path):
    build_static_sunlight_portal(_bundle(), tmp_path)
    for name in OUTPUT_FILES:
        text = _read(tmp_path, name).lower()
        assert "partisan label" not in text
        for word in ("democrat", "republican", "liberal", "conservative"):
            assert word not in text


def test_leaderboard_ranks_and_ties(tmp_path):
    result = build_static_sunlight_portal(_bundle(), tmp_path)
    rows = [(row["rank"], row["jurisdiction_id"], row["overall"]) for row in result["leaderboard"]]
    assert rows == [
        (1, "ny-town-tuxedo", 0.8),
        (1, "state-ny", 0.8),
        (3, "ny-county-suffolk", 0.5),
        (None, "fed-ruleclock", None),
    ]
    page = _read(tmp_path, "index.html")
    for label in ("Machine readability", "Timeliness", "Change history", "Structured exports", "Completeness"):
        assert f'<th scope="col">{label}</th>' in page
    assert page.count('<tr data-tier="') == 4
    assert "not measured" in page
    assert "80.0%" in page


def test_atom_feed_is_well_formed(tmp_path):
    build_static_sunlight_portal(_bundle(), tmp_path)
    root = ET.fromstring((tmp_path / "feed.atom").read_bytes())
    assert root.find(f"{ATOM}title").text == "Sunlight Pilot"
    assert root.find(f"{ATOM}updated").text == "2026-03-01T14:00:00Z"
    entries = root.findall(f"{ATOM}entry")
    assert len(entries) == 4
    first = entries[0]
    assert first.find(f"{ATOM}id").text == (
        "https://portal.example.org/sunlight/index.html#record-tuxedo-agenda-2026-03"
    )
    related = first.find(f"{ATOM}link[@rel='related']")
    assert related.get("href") == "https://tuxedogov.example/agenda?id=1&page=2"
    assert entries[3].find(f"{ATOM}title").text == "Proposed rule <comment period>"


def test_rss_feed_is_well_formed(tmp_path):
    build_static_sunlight_portal(_bundle(), tmp_path)
    channel = ET.fromstring((tmp_path / "feed.rss").read_bytes()).find("channel")
    items = channel.findall("item")
    assert len(items) == 4
    assert items[0].find("pubDate").text == "Sun, 01 Mar 2026 14:00:00 GMT"
    assert items[0].find("source").get("url") == "https://tuxedogov.example/agenda?id=1&page=2"
    assert [item.find("category").text for item in items] == ["Local", "State", "County", "Federal"]


def test_icalendar_events(tmp_path):
    build_static_sunlight_portal(_bundle(), tmp_path)
    data = (tmp_path / "calendar.ics").read_bytes()
    assert data.endswith(b"\r\n")
    lines = data.decode("utf-8").split("\r\n")[:-1]
    assert lines[0] == "BEGIN:VCALENDAR" and lines[-1] == "END:VCALENDAR"
    assert all(len(line.encode("utf-8")) <= 75 for line in lines)
    unfolded = data.decode("utf-8").replace("\r\n ", "")
    assert unfolded.count("BEGIN:VEVENT") == 2
    assert "UID:tuxedo-agenda-2026-03@portal.example.org" in unfolded
    assert "DTSTART:20260310T230000Z" in unfolded
    assert "DTEND:20260311T010000Z" in unfolded
    assert "LOCATION:Town Hall\\, Room 1" in unfolded
    assert "DTSTAMP:20260302T120000Z" in unfolded
    assert unfolded.index("tuxedo-agenda") < unfolded.index("fr-2026-0001")


def test_icalendar_folds_long_multibyte_lines(tmp_path):
    bundle = _bundle()
    bundle["records"][0]["title"] = "Ç" * 120
    build_static_sunlight_portal(bundle, tmp_path)
    data = (tmp_path / "calendar.ics").read_bytes().decode("utf-8")
    assert all(len(line.encode("utf-8")) <= 75 for line in data.split("\r\n"))
    assert "SUMMARY:" + "Ç" * 120 in data.replace("\r\n ", "")


def test_pwa_manifest(tmp_path):
    build_static_sunlight_portal(_bundle(), tmp_path)
    manifest = json.loads(_read(tmp_path, "manifest.webmanifest"))
    assert manifest["name"] == "Sunlight Pilot"
    assert manifest["start_url"] == "./index.html"
    assert manifest["display"] == "standalone"
    assert manifest["icons"][0]["src"] == "icon.svg"
    assert (tmp_path / "icon.svg").read_text(encoding="utf-8").startswith("<svg")


def test_empty_bundle_still_builds(tmp_path):
    bundle = {
        "base_url": "https://portal.example.org/",
        "generated_at": "2026-01-01T00:00:00+00:00",
        "jurisdictions": [],
        "records": [],
    }
    result = build_static_sunlight_portal(bundle, tmp_path / "nested" / "dir")
    assert result["record_count"] == 0 and result["leaderboard"] == []
    page = _read(tmp_path / "nested" / "dir", "index.html")
    assert "<title>Sunlight on Government</title>" in page
    assert "No public records yet." in page
    root = ET.fromstring((tmp_path / "nested" / "dir" / "feed.atom").read_bytes())
    assert root.find(f"{ATOM}updated").text == "2026-01-01T00:00:00Z"
    assert "BEGIN:VEVENT" not in _read(tmp_path / "nested" / "dir", "calendar.ics")


def test_control_characters_are_removed(tmp_path):
    bundle = _bundle()
    bundle["records"][0]["title"] = "Agenda\x00\x1b with\nbreak"
    build_static_sunlight_portal(bundle, tmp_path)
    assert "Agenda with break" in _read(tmp_path, "index.html")
    ET.fromstring((tmp_path / "feed.atom").read_bytes())


@pytest.mark.parametrize(
    "mutate, error",
    [
        (lambda b: b.update(base_url="javascript:alert(1)"), ValueError),
        (lambda b: b.update(generated_at="2026-01-01T00:00:00"), ValueError),
        (lambda b: b.update(generated_at="yesterday"), ValueError),
        (lambda b: b.update(jurisdictions="nope"), TypeError),
        (lambda b: b["jurisdictions"][0].update(tier="city"), ValueError),
        (lambda b: b["jurisdictions"][0].update(id="Bad Id"), ValueError),
        (lambda b: b["jurisdictions"].append(dict(b["jurisdictions"][0])), ValueError),
        (lambda b: b["jurisdictions"][0].update(accessibility={"timeliness": 1.5}), ValueError),
        (lambda b: b["jurisdictions"][0].update(accessibility={"timeliness": True}), TypeError),
        (lambda b: b["jurisdictions"][0].update(accessibility={"vibes": 0.5}), ValueError),
        (lambda b: b["records"][0].update(jurisdiction_id="nowhere"), ValueError),
        (lambda b: b["records"][0].update(source_url="ftp://x.example/a"), ValueError),
        (lambda b: b["records"][0].update(title="   "), ValueError),
        (lambda b: b["records"][0].update(title=42), TypeError),
        (lambda b: b["records"][1].update(event_end="2026-01-01T00:00:00Z"), ValueError),
        (lambda b: b["records"][0].update(event_end="2026-03-09T00:00:00Z"), ValueError),
        (lambda b: b["records"].append(dict(b["records"][0])), ValueError),
    ],
)
def test_invalid_bundles_are_rejected_before_writing(tmp_path, mutate, error):
    bundle = _bundle()
    mutate(bundle)
    with pytest.raises(error):
        build_static_sunlight_portal(bundle, tmp_path / "site")
    assert not (tmp_path / "site").exists()


def test_non_mapping_bundle_rejected(tmp_path):
    with pytest.raises(TypeError):
        build_static_sunlight_portal([], tmp_path)
