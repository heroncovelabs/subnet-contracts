import hashlib
import json
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

import pytest

from subnet_contracts.sunlight.evidence_citation import (
    build_citation_card,
    render_citation_html,
    render_citation_markdown,
)

URL = "https://records.example.gov/budget/2026/appropriations.csv"
BODY = b"line_item,amount_usd\nroads,1200000\nlibraries,450000\n"
BODY_SHA = hashlib.sha256(BODY).hexdigest()
WINDOW = ("2026-01-01T00:00:00Z", "2026-03-31T23:59:59Z")


def _card(**overrides):
    kwargs = {
        "official_url": URL,
        "retrieved_at_utc": "2026-04-02T08:15:00Z",
        "observation_window": WINDOW,
        "content": BODY,
        "title": "Municipal appropriations ledger, Q1 2026",
    }
    kwargs.update(overrides)
    return build_citation_card(**kwargs)


def test_card_carries_all_verifiable_fields():
    card = _card()
    assert card["official_url"] == URL
    assert card["retrieved_at_utc"] == "2026-04-02T08:15:00Z"
    assert card["content_sha256"] == BODY_SHA
    assert card["observation_window"] == {
        "start_utc": "2026-01-01T00:00:00Z",
        "end_utc": "2026-03-31T23:59:59Z",
    }
    assert card["http_status"] == 200
    assert card["fetch_status_badge"] == "ok"
    assert card["title"] == "Municipal appropriations ledger, Q1 2026"


def test_citation_id_is_hash_of_canonical_fields():
    card = _card()
    body = {key: value for key, value in card.items() if key != "citation_id"}
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    assert card["citation_id"] == "sha256:" + hashlib.sha256(canonical.encode()).hexdigest()


def test_card_is_json_serialisable_and_deterministic():
    assert json.dumps(_card(), sort_keys=True) == json.dumps(_card(), sort_keys=True)


def test_citation_id_changes_with_content():
    assert _card()["citation_id"] != _card(content=BODY + b"x")["citation_id"]


def test_digest_only_input_matches_content_input():
    assert _card(content=None, content_sha256=BODY_SHA) == _card()


def test_both_content_and_matching_digest_accepted():
    assert _card(content_sha256=BODY_SHA) == _card()


def test_empty_content_is_hashed():
    assert _card(content=b"")["content_sha256"] == hashlib.sha256(b"").hexdigest()


@pytest.mark.parametrize(
    "overrides",
    [
        {"content": None},
        {"content": "text, not bytes"},
        {"content": None, "content_sha256": "A" * 64},
        {"content": None, "content_sha256": "a" * 63},
        {"content_sha256": "0" * 64},
    ],
)
def test_invalid_content_inputs_rejected(overrides):
    with pytest.raises(ValueError):
        _card(**overrides)


def test_timestamps_normalised_to_utc():
    offset = timezone(timedelta(hours=-5))
    card = _card(
        retrieved_at_utc=datetime(2026, 4, 2, 3, 15, tzinfo=offset),
        observation_window={
            "start_utc": "2025-12-31T19:00:00-05:00",
            "end_utc": datetime(2026, 3, 31, 23, 59, 59, tzinfo=timezone.utc),
        },
    )
    assert card["retrieved_at_utc"] == "2026-04-02T08:15:00Z"
    assert card["observation_window"]["start_utc"] == "2026-01-01T00:00:00Z"
    assert card == _card()


def test_subsecond_precision_preserved():
    card = _card(retrieved_at_utc="2026-04-02T08:15:00.250000Z")
    assert card["retrieved_at_utc"] == "2026-04-02T08:15:00.250000Z"


def test_zero_length_window_allowed():
    card = _card(observation_window=(WINDOW[0], WINDOW[0]), retrieved_at_utc=WINDOW[0])
    assert card["observation_window"]["start_utc"] == card["observation_window"]["end_utc"]


def test_retrieval_during_window_allowed():
    assert _card(retrieved_at_utc="2026-02-15T00:00:00Z")["retrieved_at_utc"].startswith("2026-02-15")


@pytest.mark.parametrize(
    "overrides",
    [
        {"retrieved_at_utc": "2026-04-02T08:15:00"},
        {"retrieved_at_utc": datetime(2026, 4, 2)},
        {"retrieved_at_utc": "yesterday"},
        {"retrieved_at_utc": 1767225600},
        {"retrieved_at_utc": "2025-12-31T23:59:59Z"},
        {"observation_window": (WINDOW[1], WINDOW[0])},
        {"observation_window": (WINDOW[0],)},
        {"observation_window": "2026-01-01/2026-03-31"},
        {"observation_window": {"start_utc": WINDOW[0]}},
        {"observation_window": {"start": WINDOW[0], "end": WINDOW[1]}},
    ],
)
def test_invalid_timestamps_and_windows_rejected(overrides):
    with pytest.raises(ValueError):
        _card(**overrides)


@pytest.mark.parametrize(
    "url",
    [
        "",
        None,
        "ftp://records.example.gov/file",
        "javascript:alert(1)",
        "/relative/path",
        "https://",
        "https://records.example.gov/a b",
        'https://records.example.gov/"x"',
        "https://records.example.gov/<x>",
        "https://user:hunter2@records.example.gov/file",
    ],
)
def test_invalid_urls_rejected(url):
    with pytest.raises(ValueError):
        _card(official_url=url)


def test_http_url_with_query_accepted():
    url = "http://records.example.gov/search?year=2026&type=budget"
    assert _card(official_url=url)["official_url"] == url


@pytest.mark.parametrize(
    "status, badge",
    [
        (200, "ok"),
        (204, "ok"),
        (301, "redirect"),
        (304, "redirect"),
        (404, "not-found"),
        (410, "not-found"),
        (403, "client-error"),
        (429, "client-error"),
        (500, "server-error"),
        (503, "server-error"),
        (101, "informational"),
        (None, "unreachable"),
    ],
)
def test_fetch_status_badge(status, badge):
    card = _card(http_status=status)
    assert card["http_status"] == status
    assert card["fetch_status_badge"] == badge


@pytest.mark.parametrize("status", [99, 600, True, "200", 200.0])
def test_invalid_http_status_rejected(status):
    with pytest.raises(ValueError):
        _card(http_status=status)


@pytest.mark.parametrize("title", ["", "   ", 7])
def test_invalid_title_rejected(title):
    with pytest.raises(ValueError):
        _card(title=title)


def test_title_optional_and_stripped():
    assert _card(title=None)["title"] is None
    assert _card(title="  Ledger  ")["title"] == "Ledger"


def test_markdown_rendering_is_exact():
    card = _card()
    assert render_citation_markdown(card) == (
        "### Municipal appropriations ledger, Q1 2026\n"
        "\n"
        f"- Official URL: <{URL}>\n"
        "- Retrieved (UTC): `2026-04-02T08:15:00Z`\n"
        f"- Content SHA-256: `{BODY_SHA}`\n"
        "- Observation window (UTC): `2026-01-01T00:00:00Z` to `2026-03-31T23:59:59Z`\n"
        "- Fetch status: `ok` (HTTP 200)\n"
        f"- Citation ID: `{card['citation_id']}`\n"
    )


def test_markdown_rendering_is_deterministic():
    assert render_citation_markdown(_card()) == render_citation_markdown(_card())


def test_markdown_default_title_and_unreachable_status():
    text = render_citation_markdown(_card(title=None, http_status=None))
    assert text.startswith("### Public record citation\n")
    assert "- Fetch status: `unreachable` (no response)\n" in text


def test_markdown_escapes_title_markup():
    text = render_citation_markdown(_card(title="Ledger [draft](x)\n# *v2*"))
    heading = text.splitlines()[0]
    assert heading == r"### Ledger \[draft\]\(x\) \# \*v2\*"


def test_html_rendering_is_well_formed_and_escaped():
    url = "https://records.example.gov/search?year=2026&type=budget"
    card = _card(official_url=url, title="Ledger <script>alert(1)</script> & notes")
    fragment = render_citation_html(card)
    assert "<script>" not in fragment
    root = ET.fromstring(fragment)
    assert root.tag == "article"
    assert root.get("id") == card["citation_id"].replace(":", "-")
    assert root.find("h3").text == "Ledger <script>alert(1)</script> & notes"
    link = root.find(".//a")
    assert link.get("href") == url
    assert link.text == url
    times = [node.get("datetime") for node in root.iter("time")]
    assert times == ["2026-04-02T08:15:00Z", "2026-01-01T00:00:00Z", "2026-03-31T23:59:59Z"]
    badge = root.find(".//span")
    assert badge.get("class") == "fetch-status fetch-status-ok"
    assert badge.text == "ok"
    codes = [node.text for node in root.iter("code")]
    assert codes == [BODY_SHA, card["citation_id"]]


def test_html_rendering_is_deterministic():
    assert render_citation_html(_card()) == render_citation_html(_card())
    assert render_citation_html(_card()).endswith("</article>\n")


@pytest.mark.parametrize("render", [render_citation_markdown, render_citation_html])
def test_renderers_reject_tampered_cards(render):
    tampered = dict(_card())
    tampered["content_sha256"] = "0" * 64
    with pytest.raises(ValueError):
        render(tampered)


@pytest.mark.parametrize("render", [render_citation_markdown, render_citation_html])
def test_renderers_reject_non_cards(render):
    card = _card()
    with pytest.raises(ValueError):
        render({key: value for key, value in card.items() if key != "title"})
    with pytest.raises(ValueError):
        render({**card, "commentary": "extra"})
    with pytest.raises(ValueError):
        render([card])


def test_renderers_accept_json_roundtripped_card():
    card = _card()
    restored = json.loads(json.dumps(card))
    assert render_citation_markdown(restored) == render_citation_markdown(card)
    assert render_citation_html(restored) == render_citation_html(card)
