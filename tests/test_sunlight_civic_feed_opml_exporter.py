"""Deterministic tests for the civic feed OPML 2.0 exporter."""

import xml.etree.ElementTree as ET

import pytest

from subnet_contracts.sunlight.civic_feed_opml_exporter import (
    FEED_KINDS,
    TIERS,
    FeedSubscription,
    export_civic_opml,
)


def _subscriptions():
    return [
        FeedSubscription(
            title="Federal Register: EPA",
            url="https://www.federalregister.gov/api/v1/documents.rss?agencies[]=epa",
            tier="federal",
        ),
        FeedSubscription(
            title="Town Council Agendas",
            url="https://www.townofbluffton.sc.gov/agendas.rss",
            tier="local",
            html_url="https://www.townofbluffton.sc.gov/agendas",
        ),
        FeedSubscription(
            title="State Hearings Calendar",
            url="webcal://legislature.example.gov/hearings.ics",
            tier="state",
            kind="ics",
        ),
        FeedSubscription(
            title="County News",
            url="https://county.example.gov/news.atom",
            tier="county",
            kind="atom",
        ),
        FeedSubscription(
            title="board of zoning appeals",
            url="https://www.townofbluffton.sc.gov/bza.ics",
            tier="local",
            kind="ics",
        ),
    ]


def _parse(document):
    return ET.fromstring(document.encode("utf-8"))


def test_document_is_opml_2_with_head_and_title():
    document = export_civic_opml(_subscriptions())
    assert document.startswith('<?xml version="1.0" encoding="UTF-8"?>\n')
    root = _parse(document)
    assert root.tag == "opml"
    assert root.get("version") == "2.0"
    assert root.findtext("head/title") == "Sunlight Civic Feeds"
    assert root.findtext("head/docs") == "http://opml.org/spec2.opml"
    assert root.find("body") is not None


def test_custom_title():
    root = _parse(export_civic_opml(_subscriptions(), title="  Maria's Feeds & Calendars "))
    assert root.findtext("head/title") == "Maria's Feeds & Calendars"


def test_groups_by_tier_in_fixed_order():
    root = _parse(export_civic_opml(_subscriptions()))
    groups = root.findall("body/outline")
    assert [g.get("text") for g in groups] == ["Local", "County", "State", "Federal"]
    assert [g.get("title") for g in groups] == ["Local", "County", "State", "Federal"]
    assert all(g.get("type") is None for g in groups)


def test_empty_tiers_are_omitted():
    subs = [FeedSubscription(title="Fed", url="https://fed.example.gov/feed.xml", tier="federal")]
    root = _parse(export_civic_opml(subs))
    assert [g.get("text") for g in root.findall("body/outline")] == ["Federal"]


def test_feeds_sorted_case_insensitively_within_tier():
    root = _parse(export_civic_opml(_subscriptions()))
    local = root.findall("body/outline")[0]
    assert [o.get("text") for o in local] == ["board of zoning appeals", "Town Council Agendas"]


def test_rss_and_atom_outline_attributes():
    root = _parse(export_civic_opml(_subscriptions()))
    local, county, _, federal = root.findall("body/outline")
    council = local[1]
    assert council.attrib == {
        "text": "Town Council Agendas",
        "title": "Town Council Agendas",
        "type": "rss",
        "version": "RSS",
        "xmlUrl": "https://www.townofbluffton.sc.gov/agendas.rss",
        "htmlUrl": "https://www.townofbluffton.sc.gov/agendas",
    }
    news = county[0]
    assert news.get("type") == "rss"
    assert news.get("version") == "ATOM"
    assert news.get("xmlUrl") == "https://county.example.gov/news.atom"
    assert news.get("htmlUrl") is None
    # Query strings with brackets survive escaping and round-trip exactly.
    assert federal[0].get("xmlUrl") == (
        "https://www.federalregister.gov/api/v1/documents.rss?agencies[]=epa"
    )


def test_ics_outline_uses_link_type():
    root = _parse(export_civic_opml(_subscriptions()))
    state = root.findall("body/outline")[2]
    hearings = state[0]
    assert hearings.attrib == {
        "text": "State Hearings Calendar",
        "title": "State Hearings Calendar",
        "type": "link",
        "url": "webcal://legislature.example.gov/hearings.ics",
    }


def test_output_independent_of_input_order():
    subs = _subscriptions()
    assert export_civic_opml(subs) == export_civic_opml(list(reversed(subs)))


def test_output_is_deterministic_across_calls():
    assert export_civic_opml(_subscriptions()) == export_civic_opml(_subscriptions())


def test_accepts_any_iterable():
    subs = _subscriptions()
    assert export_civic_opml(iter(subs)) == export_civic_opml(tuple(subs))


def test_special_characters_are_escaped():
    subs = [
        FeedSubscription(
            title='Parks & Rec <"Budget">',
            url="https://city.example.gov/feed?a=1&b=2",
            tier="local",
        )
    ]
    document = export_civic_opml(subs)
    assert "&amp;" in document
    outline = _parse(document).find("body/outline/outline")
    assert outline.get("text") == 'Parks & Rec <"Budget">'
    assert outline.get("xmlUrl") == "https://city.example.gov/feed?a=1&b=2"


def test_unicode_titles_round_trip():
    subs = [FeedSubscription(title="Conseil municipal — Québec", url="https://qc.example/f", tier="local")]
    outline = _parse(export_civic_opml(subs)).find("body/outline/outline")
    assert outline.get("text") == "Conseil municipal — Québec"


def test_identical_duplicates_collapse():
    subs = _subscriptions()
    root = _parse(export_civic_opml(subs + _subscriptions()))
    assert len(root.findall("body/outline/outline")) == len(subs)


def test_conflicting_duplicate_url_raises():
    subs = [
        FeedSubscription(title="Agendas", url="https://x.example.gov/a.rss", tier="local"),
        FeedSubscription(title="Agendas", url="https://x.example.gov/a.rss", tier="county"),
    ]
    with pytest.raises(ValueError, match="conflicting"):
        export_civic_opml(subs)


def test_empty_subscriptions_raise():
    with pytest.raises(ValueError, match="at least one"):
        export_civic_opml([])


@pytest.mark.parametrize("title", ["", "   ", None, "bad\x00title"])
def test_invalid_document_title_raises(title):
    with pytest.raises(ValueError):
        export_civic_opml(_subscriptions(), title=title)


def test_title_is_keyword_only():
    with pytest.raises(TypeError):
        export_civic_opml(_subscriptions(), "Positional")  # type: ignore[misc]


def test_non_subscription_item_raises_type_error():
    with pytest.raises(TypeError):
        export_civic_opml([{"title": "x", "url": "https://x.example", "tier": "local"}])


def test_subscription_normalises_fields():
    sub = FeedSubscription(
        title="  Council  ",
        url=" https://x.example.gov/feed ",
        tier="LOCAL",
        kind="Atom",
    )
    assert sub.title == "Council"
    assert sub.url == "https://x.example.gov/feed"
    assert sub.tier == "local"
    assert sub.kind == "atom"
    assert sub.html_url is None


def test_subscription_is_frozen():
    sub = FeedSubscription(title="A", url="https://x.example/f", tier="state")
    with pytest.raises(AttributeError):
        sub.title = "B"  # type: ignore[misc]


def test_constants():
    assert TIERS == ("local", "county", "state", "federal")
    assert FEED_KINDS == ("atom", "rss", "ics")


@pytest.mark.parametrize(
    "overrides, message",
    [
        ({"title": ""}, "title"),
        ({"title": "tab\x0bchar"}, "title"),
        ({"tier": "city"}, "tier"),
        ({"tier": ""}, "tier"),
        ({"kind": "json"}, "kind"),
        ({"url": ""}, "url"),
        ({"url": "ftp://x.example/feed"}, "url"),
        ({"url": "/relative/feed.rss"}, "url"),
        ({"url": "https://x.example/has space"}, "url"),
        ({"url": "webcal://x.example/cal.ics"}, "url"),
        ({"html_url": "javascript:alert(1)"}, "html_url"),
        ({"html_url": "webcal://x.example/page"}, "html_url"),
    ],
)
def test_invalid_subscription_fields_raise(overrides, message):
    fields = {"title": "Feed", "url": "https://x.example/feed", "tier": "local", "kind": "rss"}
    fields.update(overrides)
    with pytest.raises(ValueError, match=message):
        FeedSubscription(**fields)


def test_webcal_allowed_only_for_ics():
    sub = FeedSubscription(title="Cal", url="webcal://x.example/c.ics", tier="county", kind="ics")
    assert sub.url == "webcal://x.example/c.ics"
