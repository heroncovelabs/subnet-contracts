"""Deterministic tests for the Sunlight static-site PWA manifest builder.

Fixtures describe public bodies and record feeds only; no personal names or
individual-level data are used.
"""
import json

import pytest

from subnet_contracts.sunlight.pwa_manifest_builder import (
    build_feed_directory,
    build_pwa_manifest,
    render_static_files,
)


def _feed(feed_id, jurisdiction="us-ny-nyc", **fields):
    feed = {
        "feed_id": feed_id,
        "jurisdiction": jurisdiction,
        "title": f"{feed_id} public records",
        "url": f"/feeds/{feed_id}.xml",
        "channels": ["agendas"],
    }
    feed.update(fields)
    return feed


def _feeds():
    return [
        _feed("cb7-minutes", channels=["minutes"]),
        _feed("fl-senate-agendas", jurisdiction="us-fl", channels=["agendas", "notices"], format="atom"),
        _feed("cb7-agendas", channels=["agendas", "notices"]),
        _feed(
            "fl-house-bills",
            jurisdiction="us-fl",
            channels=["bills"],
            format="json",
            url="https://example.gov/house/feed.json",
        ),
    ]


# --- build_pwa_manifest -----------------------------------------------------


def test_manifest_defaults():
    manifest = build_pwa_manifest("City Council Records Portal")
    assert manifest == {
        "background_color": "#ffffff",
        "display": "standalone",
        "icons": [],
        "lang": "en",
        "name": "City Council Records Portal",
        "scope": "/",
        "short_name": "City Council",
        "start_url": "/",
        "theme_color": "#1f3a5f",
    }


def test_manifest_full_options_and_normalization():
    manifest = build_pwa_manifest(
        "  County Open Meetings  ",
        short_name="Meetings",
        description="Agendas, minutes and notices from public bodies.",
        start_url="/portal/index.html",
        scope="/portal",
        display="minimal-ui",
        theme_color="#ABC",
        background_color="#00FF00",
        lang="es-US",
    )
    assert manifest["name"] == "County Open Meetings"
    assert manifest["short_name"] == "Meetings"
    assert manifest["description"] == "Agendas, minutes and notices from public bodies."
    assert manifest["scope"] == "/portal/"
    assert manifest["start_url"] == "/portal/index.html"
    assert manifest["display"] == "minimal-ui"
    assert manifest["theme_color"] == "#abc"
    assert manifest["background_color"] == "#00ff00"
    assert manifest["lang"] == "es-US"


def test_manifest_start_url_equal_to_scope_without_slash():
    manifest = build_pwa_manifest("Portal", start_url="/portal", scope="/portal/")
    assert manifest["start_url"] == "/portal"


def test_manifest_icons_sorted_typed_and_deduplicated():
    icons = [
        {"src": "/icons/icon-512.png", "sizes": "512x512"},
        {"src": "/icons/icon.svg", "sizes": "any"},
        {"src": "/icons/mask-192.webp", "sizes": "192x192", "purpose": "maskable"},
        {"src": "/icons/icon-192.png", "sizes": "192x192"},
        {"src": "/icons/icon-512.png", "sizes": "512x512"},
    ]
    manifest = build_pwa_manifest("Portal", icons=icons)
    assert manifest["icons"] == [
        {"purpose": "any", "sizes": "any", "src": "/icons/icon.svg", "type": "image/svg+xml"},
        {"purpose": "any", "sizes": "192x192", "src": "/icons/icon-192.png", "type": "image/png"},
        {"purpose": "maskable", "sizes": "192x192", "src": "/icons/mask-192.webp", "type": "image/webp"},
        {"purpose": "any", "sizes": "512x512", "src": "/icons/icon-512.png", "type": "image/png"},
    ]
    assert build_pwa_manifest("Portal", icons=reversed(icons)) == manifest


@pytest.mark.parametrize(
    "kwargs",
    [
        {"start_url": "https://example.gov/"},
        {"start_url": "//cdn.example.gov/"},
        {"start_url": "relative/index.html"},
        {"start_url": "/a/../b"},
        {"start_url": "/with space"},
        {"start_url": "/other/", "scope": "/portal/"},
        {"start_url": "/portalx", "scope": "/portal"},
        {"display": "window"},
        {"theme_color": "blue"},
        {"background_color": "#12345"},
        {"lang": "english"},
        {"short_name": "   "},
        {"icons": [{"src": "/icon.gif", "sizes": "64x64"}]},
        {"icons": [{"src": "/icon.png", "sizes": "64x32"}]},
        {"icons": [{"src": "/icon.png", "sizes": "0x0"}]},
        {"icons": [{"src": "/icon.png", "sizes": "64x64", "purpose": "badge"}]},
        {"icons": [{"src": "https://example.gov/icon.png", "sizes": "64x64"}]},
    ],
)
def test_manifest_rejects_invalid_values(kwargs):
    with pytest.raises(ValueError):
        build_pwa_manifest("Portal", **kwargs)


@pytest.mark.parametrize(
    "name, kwargs",
    [
        (None, {}),
        (42, {}),
        ("Portal", {"icons": ["/icon.png"]}),
        ("Portal", {"icons": [{"sizes": "64x64"}]}),
    ],
)
def test_manifest_rejects_wrong_types(name, kwargs):
    with pytest.raises(TypeError):
        build_pwa_manifest(name, **kwargs)


def test_manifest_rejects_empty_name():
    with pytest.raises(ValueError):
        build_pwa_manifest("")


# --- build_feed_directory ---------------------------------------------------


def test_feed_directory_structure():
    directory = build_feed_directory(_feeds())
    assert directory["feed_count"] == 4
    assert directory["channels"] == {
        "agendas": ["cb7-agendas", "fl-senate-agendas"],
        "bills": ["fl-house-bills"],
        "minutes": ["cb7-minutes"],
        "notices": ["cb7-agendas", "fl-senate-agendas"],
    }
    assert list(directory["jurisdictions"]) == ["us-fl", "us-ny-nyc"]
    florida = directory["jurisdictions"]["us-fl"]
    assert florida["channels"] == ["agendas", "bills", "notices"]
    assert florida["feeds"] == [
        {
            "channels": ["bills"],
            "feed_id": "fl-house-bills",
            "format": "json",
            "title": "fl-house-bills public records",
            "type": "application/feed+json",
            "url": "https://example.gov/house/feed.json",
        },
        {
            "channels": ["agendas", "notices"],
            "feed_id": "fl-senate-agendas",
            "format": "atom",
            "title": "fl-senate-agendas public records",
            "type": "application/atom+xml",
            "url": "/feeds/fl-senate-agendas.xml",
        },
    ]
    nyc = directory["jurisdictions"]["us-ny-nyc"]
    assert [feed["feed_id"] for feed in nyc["feeds"]] == ["cb7-agendas", "cb7-minutes"]
    assert all(feed["type"] == "application/rss+xml" for feed in nyc["feeds"])


def test_feed_directory_is_order_independent():
    assert build_feed_directory(_feeds()) == build_feed_directory(list(reversed(_feeds())))


def test_feed_directory_empty():
    assert build_feed_directory([]) == {"channels": {}, "feed_count": 0, "jurisdictions": {}}


def test_feed_channels_deduplicated_and_format_case_insensitive():
    directory = build_feed_directory([_feed("a", channels=["notices", "agendas", "notices"], format="RSS")])
    feed = directory["jurisdictions"]["us-ny-nyc"]["feeds"][0]
    assert feed["channels"] == ["agendas", "notices"]
    assert feed["format"] == "rss"


def test_feed_directory_does_not_mutate_input():
    feeds = _feeds()
    snapshot = json.dumps(feeds, sort_keys=True)
    build_feed_directory(feeds)
    assert json.dumps(feeds, sort_keys=True) == snapshot


def test_feed_directory_rejects_duplicate_ids():
    with pytest.raises(ValueError, match="duplicate feed_id"):
        build_feed_directory([_feed("a"), _feed("a", jurisdiction="us-fl")])


@pytest.mark.parametrize(
    "overrides",
    [
        {"feed_id": "Bad ID"},
        {"jurisdiction": "US/NY"},
        {"title": ""},
        {"url": "http://example.gov/feed.xml"},
        {"url": "https://"},
        {"url": "feeds/a.xml"},
        {"format": "csv"},
        {"channels": []},
        {"channels": ["Agendas"]},
    ],
)
def test_feed_directory_rejects_invalid_fields(overrides):
    feed = _feed("a")
    feed.update(overrides)
    with pytest.raises(ValueError):
        build_feed_directory([feed])


@pytest.mark.parametrize(
    "feeds",
    [
        "not-a-list",
        {"feed_id": "a"},
        None,
        ["not-a-mapping"],
        [_feed("a", channels="agendas")],
        [_feed("a", channels=None)],
        [_feed("a", title=7)],
    ],
)
def test_feed_directory_rejects_wrong_types(feeds):
    with pytest.raises(TypeError):
        build_feed_directory(feeds)


# --- render_static_files ----------------------------------------------------


def test_render_static_files_paths_and_contents():
    manifest = build_pwa_manifest("Civic Records")
    directory = build_feed_directory(_feeds())
    files = render_static_files(manifest, directory)
    assert list(files) == [
        "feeds/channels.json",
        "feeds/index.json",
        "feeds/us-fl.json",
        "feeds/us-ny-nyc.json",
        "manifest.webmanifest",
    ]
    assert all(text.endswith("\n") for text in files.values())
    assert json.loads(files["manifest.webmanifest"]) == manifest
    assert json.loads(files["feeds/channels.json"]) == directory["channels"]
    assert json.loads(files["feeds/index.json"]) == {
        "feed_count": 4,
        "jurisdictions": {
            "us-fl": {"channels": ["agendas", "bills", "notices"], "href": "/feeds/us-fl.json"},
            "us-ny-nyc": {"channels": ["agendas", "minutes", "notices"], "href": "/feeds/us-ny-nyc.json"},
        },
    }
    florida = json.loads(files["feeds/us-fl.json"])
    assert florida["jurisdiction"] == "us-fl"
    assert florida["feeds"] == directory["jurisdictions"]["us-fl"]["feeds"]


def test_render_static_files_is_byte_identical_across_runs():
    first = render_static_files(build_pwa_manifest("Portal"), build_feed_directory(_feeds()))
    second = render_static_files(
        build_pwa_manifest("Portal"), build_feed_directory(list(reversed(_feeds())))
    )
    assert first == second
    assert first["feeds/channels.json"].startswith('{\n  "agendas": [\n')


def test_render_static_files_with_empty_directory():
    files = render_static_files(build_pwa_manifest("Portal"), build_feed_directory([]))
    assert list(files) == ["feeds/channels.json", "feeds/index.json", "manifest.webmanifest"]
    assert json.loads(files["feeds/index.json"]) == {"feed_count": 0, "jurisdictions": {}}


def test_render_preserves_non_ascii_text():
    manifest = build_pwa_manifest("Registros Públicos", lang="es")
    files = render_static_files(manifest, build_feed_directory([]))
    assert "Registros Públicos" in files["manifest.webmanifest"]
