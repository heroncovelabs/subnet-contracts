import xml.etree.ElementTree as ET

import pytest

from subnet_contracts.sunlight.rss_atom_builder import (
    GUID_PREFIX,
    build_jurisdiction_feeds,
    diff_item_guid,
    jurisdiction_slug,
    render_atom_feed,
    render_rss_feed,
)

ATOM = "{http://www.w3.org/2005/Atom}"
BASE = "https://feeds.example.org/sunlight/"


def _item(**overrides):
    item = {
        "jurisdiction": "Springfield, IL",
        "record_id": "ORD-2026-014",
        "change": "modified",
        "title": "Ordinance 14 amended",
        "summary": "Section 3 text changed",
        "url": "https://example.org/records/ord-14",
        "changed_at": "2026-03-01T12:00:00Z",
    }
    item.update(overrides)
    return item


def _items():
    return [
        _item(),
        _item(
            record_id="AG-7",
            change="added",
            title="Agenda 7 posted",
            url="https://example.org/records/ag-7",
            changed_at="2026-03-02T09:30:00+02:00",
        ),
        _item(
            record_id="MIN-3",
            change="removed",
            title="Minutes 3 withdrawn",
            summary=None,
            url="https://example.org/records/min-3",
            changed_at="2026-02-15T00:00:00Z",
        ),
    ]


# --------------------------------------------------------------------------
# GUIDs and slugs


def test_guid_is_stable_and_prefixed():
    guid = diff_item_guid(_item())
    assert guid == diff_item_guid(_item())
    assert guid.startswith(GUID_PREFIX)
    assert len(guid) == len(GUID_PREFIX) + 64


def test_guid_ignores_wording_and_unknown_keys():
    guid = diff_item_guid(_item())
    assert diff_item_guid(_item(title="Reworded", summary="Other", extra=1)) == guid


def test_guid_normalizes_equivalent_timestamps():
    utc = diff_item_guid(_item(changed_at="2026-03-01T12:00:00Z"))
    offset = diff_item_guid(_item(changed_at="2026-03-01T14:00:00.500+02:00"))
    assert utc == offset


@pytest.mark.parametrize(
    "field,value",
    [
        ("jurisdiction", "Shelbyville"),
        ("record_id", "ORD-2026-015"),
        ("change", "added"),
        ("changed_at", "2026-03-01T12:00:01Z"),
        ("url", "https://example.org/records/other"),
    ],
)
def test_guid_changes_with_identifying_fields(field, value):
    assert diff_item_guid(_item(**{field: value})) != diff_item_guid(_item())


@pytest.mark.parametrize(
    "name,slug",
    [
        ("Springfield, IL", "springfield-il"),
        ("  NYC Community Board 7 ", "nyc-community-board-7"),
        ("Teton County (WY)", "teton-county-wy"),
    ],
)
def test_jurisdiction_slug(name, slug):
    assert jurisdiction_slug(name) == slug


@pytest.mark.parametrize("name", ["", "   ", "---", "東京", None])
def test_jurisdiction_slug_rejects_unusable_names(name):
    with pytest.raises(ValueError):
        jurisdiction_slug(name)


# --------------------------------------------------------------------------
# RSS


def test_rss_happy_path():
    xml = render_rss_feed("Springfield, IL", _items(), base_url=BASE)
    assert xml.startswith('<?xml version="1.0" encoding="utf-8"?>')
    root = ET.fromstring(xml)
    assert root.tag == "rss" and root.get("version") == "2.0"
    channel = root.find("channel")
    assert channel.findtext("title") == "Springfield, IL public-record changes"
    assert channel.findtext("link") == BASE + "springfield-il/rss.xml"
    self_link = channel.find(f"{ATOM}link")
    assert self_link.get("rel") == "self"
    assert self_link.get("href") == BASE + "springfield-il/rss.xml"
    assert channel.findtext("lastBuildDate") == "Mon, 02 Mar 2026 07:30:00 GMT"

    items = channel.findall("item")
    assert [i.findtext("category") for i in items] == ["added", "modified", "removed"]
    assert items[0].findtext("title") == "[added] Agenda 7 posted"
    assert items[0].findtext("link") == "https://example.org/records/ag-7"
    assert items[0].findtext("pubDate") == "Mon, 02 Mar 2026 07:30:00 GMT"
    assert items[1].findtext("description") == "Section 3 text changed"
    assert items[2].findtext("description") == ""
    guid = items[1].find("guid")
    assert guid.get("isPermaLink") == "false"
    assert guid.text == diff_item_guid(_item())


def test_rss_is_deterministic_regardless_of_input_order():
    forward = render_rss_feed("Springfield, IL", _items(), base_url=BASE)
    backward = render_rss_feed("Springfield, IL", list(reversed(_items())), base_url=BASE)
    assert forward == backward


def test_rss_empty_feed_uses_epoch():
    channel = ET.fromstring(render_rss_feed("Springfield, IL", [], base_url=BASE)).find("channel")
    assert channel.findall("item") == []
    assert channel.findtext("lastBuildDate") == "Thu, 01 Jan 1970 00:00:00 GMT"


def test_rss_deduplicates_by_guid_keeping_first():
    items = [_item(title="First wording"), _item(title="Second wording")]
    channel = ET.fromstring(render_rss_feed("Springfield, IL", items, base_url=BASE)).find("channel")
    assert [i.findtext("title") for i in channel.findall("item")] == ["[modified] First wording"]


def test_ties_are_broken_by_guid():
    items = [_item(record_id="B"), _item(record_id="A")]
    channel = ET.fromstring(render_rss_feed("Springfield, IL", items, base_url=BASE)).find("channel")
    guids = [i.findtext("guid") for i in channel.findall("item")]
    assert guids == sorted(guids)


def test_rss_escapes_markup_and_illegal_characters():
    item = _item(
        jurisdiction="A&B <County>",
        title='Rule "5" <b>bold</b> & more\x00',
        summary="x < y & y > z",
        url="https://example.org/r?a=1&b=2",
    )
    xml = render_rss_feed("A&B <County>", [item], base_url=BASE)
    assert "<b>" not in xml and "\x00" not in xml
    channel = ET.fromstring(xml).find("channel")
    assert channel.findtext("title") == "A&B <County> public-record changes"
    assert channel.findtext("link") == BASE + "a-b-county/rss.xml"
    entry = channel.find("item")
    assert entry.findtext("title") == '[modified] Rule "5" <b>bold</b> & more\N{REPLACEMENT CHARACTER}'
    assert entry.findtext("description") == "x < y & y > z"
    assert entry.findtext("link") == "https://example.org/r?a=1&b=2"


def test_rss_rejects_items_from_other_jurisdictions():
    with pytest.raises(ValueError, match="does not match"):
        render_rss_feed("Springfield, IL", [_item(jurisdiction="Shelbyville")], base_url=BASE)


# --------------------------------------------------------------------------
# Atom


def test_atom_happy_path():
    xml = render_atom_feed("Springfield, IL", _items(), base_url=BASE)
    root = ET.fromstring(xml)
    assert root.tag == f"{ATOM}feed"
    feed_url = BASE + "springfield-il/atom.xml"
    assert root.findtext(f"{ATOM}id") == feed_url
    assert root.find(f"{ATOM}link").get("href") == feed_url
    assert root.findtext(f"{ATOM}updated") == "2026-03-02T07:30:00Z"
    assert root.findtext(f"{ATOM}author/{ATOM}name") == "Sunlight on Government"

    entries = root.findall(f"{ATOM}entry")
    assert [e.find(f"{ATOM}category").get("term") for e in entries] == [
        "added",
        "modified",
        "removed",
    ]
    middle = entries[1]
    assert middle.findtext(f"{ATOM}id") == diff_item_guid(_item())
    assert middle.findtext(f"{ATOM}title") == "[modified] Ordinance 14 amended"
    assert middle.findtext(f"{ATOM}updated") == "2026-03-01T12:00:00Z"
    assert middle.find(f"{ATOM}link").get("href") == "https://example.org/records/ord-14"
    assert middle.findtext(f"{ATOM}summary") == "Section 3 text changed"


def test_atom_and_rss_share_guids():
    rss = ET.fromstring(render_rss_feed("Springfield, IL", _items(), base_url=BASE))
    atom = ET.fromstring(render_atom_feed("Springfield, IL", _items(), base_url=BASE))
    rss_guids = [g.text for g in rss.iter("guid")]
    atom_ids = [e.findtext(f"{ATOM}id") for e in atom.findall(f"{ATOM}entry")]
    assert rss_guids == atom_ids


def test_atom_empty_feed_uses_epoch():
    root = ET.fromstring(render_atom_feed("Springfield, IL", [], base_url=BASE))
    assert root.findall(f"{ATOM}entry") == []
    assert root.findtext(f"{ATOM}updated") == "1970-01-01T00:00:00Z"


def test_atom_escapes_attribute_values():
    item = _item(url='https://example.org/r?q="x"&y=<1>')
    root = ET.fromstring(render_atom_feed("Springfield, IL", [item], base_url=BASE))
    link = root.find(f"{ATOM}entry/{ATOM}link")
    assert link.get("href") == 'https://example.org/r?q="x"&y=<1>'


def test_accepts_generators():
    gen = (item for item in _items())
    assert render_atom_feed("Springfield, IL", gen, base_url=BASE) == render_atom_feed(
        "Springfield, IL", _items(), base_url=BASE
    )


# --------------------------------------------------------------------------
# Per-jurisdiction bundle


def test_build_jurisdiction_feeds_groups_by_jurisdiction():
    items = _items() + [
        _item(jurisdiction="Shelbyville", record_id="BUD-1", title="Budget adopted")
    ]
    feeds = build_jurisdiction_feeds(items, base_url=BASE)
    assert list(feeds) == ["shelbyville", "springfield-il"]
    assert set(feeds["shelbyville"]) == {"rss", "atom"}
    assert feeds["springfield-il"]["rss"] == render_rss_feed(
        "Springfield, IL", _items(), base_url=BASE
    )
    assert feeds["springfield-il"]["atom"] == render_atom_feed(
        "Springfield, IL", _items(), base_url=BASE
    )
    shelby = ET.fromstring(feeds["shelbyville"]["rss"]).find("channel")
    assert [i.findtext("title") for i in shelby.findall("item")] == ["[modified] Budget adopted"]


def test_build_jurisdiction_feeds_is_deterministic():
    items = _items() + [_item(jurisdiction="Shelbyville")]
    assert build_jurisdiction_feeds(items, base_url=BASE) == build_jurisdiction_feeds(
        list(reversed(items)), base_url=BASE
    )


def test_build_jurisdiction_feeds_empty():
    assert build_jurisdiction_feeds([], base_url=BASE) == {}


def test_build_jurisdiction_feeds_rejects_slug_collisions():
    items = [_item(jurisdiction="Springfield IL"), _item(jurisdiction="Springfield, IL")]
    with pytest.raises(ValueError, match="share the feed slug"):
        build_jurisdiction_feeds(items, base_url=BASE)


# --------------------------------------------------------------------------
# Validation


@pytest.mark.parametrize(
    "overrides,message",
    [
        ({"change": "renamed"}, "change"),
        ({"record_id": "  "}, "record_id"),
        ({"title": None}, "title"),
        ({"summary": 5}, "summary"),
        ({"url": "ftp://example.org/x"}, "url"),
        ({"url": "https://example.org/a b"}, "url"),
        ({"changed_at": "yesterday"}, "changed_at"),
        ({"changed_at": "2026-03-01T12:00:00"}, "UTC offset"),
    ],
)
def test_invalid_items_raise_value_error(overrides, message):
    with pytest.raises(ValueError, match=message):
        render_rss_feed("Springfield, IL", [_item(**overrides)], base_url=BASE)


@pytest.mark.parametrize("items", ["not items", {"a": 1}, 42, [["not", "a", "mapping"]]])
def test_non_iterable_or_non_mapping_items_raise_type_error(items):
    with pytest.raises(TypeError):
        render_atom_feed("Springfield, IL", items, base_url=BASE)
    with pytest.raises(TypeError):
        build_jurisdiction_feeds(items, base_url=BASE)


@pytest.mark.parametrize("base_url", ["", "feeds.example.org", "mailto:a@example.org"])
def test_invalid_base_url(base_url):
    with pytest.raises(ValueError, match="base_url"):
        render_rss_feed("Springfield, IL", [], base_url=base_url)
    with pytest.raises(ValueError, match="base_url"):
        build_jurisdiction_feeds([], base_url=base_url)
