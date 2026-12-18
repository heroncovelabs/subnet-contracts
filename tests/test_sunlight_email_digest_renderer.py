from datetime import date, datetime
from html.parser import HTMLParser

import pytest

from subnet_contracts.sunlight.email_digest_renderer import EmailDigest, render_email_digest

TODAY = date(2026, 12, 18)


def _agenda(**overrides):
    base = {
        "agenda_id": "CC-2026-12-21",
        "meeting_date": "2026-12-21",
        "official_url": "https://records.example.gov/agenda/123",
        "added": ["2026-102", "2026-101"],
        "removed": ["2026-090"],
        "modified": [],
        "reordered": None,
    }
    base.update(overrides)
    return base


def _deadline(**overrides):
    base = {
        "document_id": "EPA-HQ-OW-2026-0101-0001",
        "close_date": "2026-12-19",
        "official_url": "https://www.regulations.gov/commenton/EPA-HQ-OW-2026-0101-0001",
    }
    base.update(overrides)
    return base


class _TagCollector(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags = []
        self.links = []

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        if tag == "a":
            self.links.append(dict(attrs)["href"])


def test_plain_text_happy_path():
    digest = render_email_digest([_agenda()], [_deadline()], TODAY)
    assert isinstance(digest, EmailDigest)
    assert digest.subject == "Sunlight digest 2026-12-18: 3 agenda changes, 1 comment deadline"
    assert digest.text == (
        "Sunlight digest for 2026-12-18\n"
        "\n"
        "Agenda changes: 3 changes across 1 agenda "
        "(added 2, removed 1, modified 0, reordered 0)\n"
        "\n"
        "- Agenda CC-2026-12-21 (meeting 2026-12-21)\n"
        "  Added (2): 2026-101, 2026-102\n"
        "  Removed (1): 2026-090\n"
        "  Official URL: https://records.example.gov/agenda/123\n"
        "\n"
        "Comment deadlines within 7 days: 1 (0 outside window)\n"
        "\n"
        "- EPA-HQ-OW-2026-0101-0001: closes 2026-12-19 (1 day left)\n"
        "  Official URL: https://www.regulations.gov/commenton/EPA-HQ-OW-2026-0101-0001\n"
    )


def test_html_is_well_formed_and_links_official_urls():
    digest = render_email_digest([_agenda()], [_deadline()], TODAY)
    assert digest.html.startswith("<!DOCTYPE html>\n<html lang=\"en\">")
    assert digest.html.endswith("</body>\n</html>\n")
    parser = _TagCollector()
    parser.feed(digest.html)
    assert parser.links == [
        "https://records.example.gov/agenda/123",
        "https://www.regulations.gov/commenton/EPA-HQ-OW-2026-0101-0001",
    ]
    assert "script" not in parser.tags
    assert "style" not in parser.tags
    assert "Added (2): 2026-101, 2026-102" in digest.html
    assert "closes 2026-12-19 (1 day left)" in digest.html


def test_only_ids_dates_counts_and_urls_are_rendered():
    agenda = _agenda(title="Approve contract", summary="Council member opposed")
    deadline = _deadline(title="Water Quality Standards", note="controversial")
    digest = render_email_digest([agenda], [deadline], TODAY)
    for body in (digest.subject, digest.text, digest.html):
        for leaked in ("Approve contract", "opposed", "Water Quality", "controversial"):
            assert leaked not in body


def test_html_escapes_ids_and_urls():
    agenda = _agenda(
        agenda_id="<b>CC</b>",
        added=["A&B"],
        removed=[],
        official_url='https://example.gov/a?x=1&y="2"',
    )
    digest = render_email_digest([agenda], [], TODAY)
    assert "<b>CC</b>" not in digest.html
    assert "&lt;b&gt;CC&lt;/b&gt;" in digest.html
    assert "A&amp;B" in digest.html
    assert 'href="https://example.gov/a?x=1&amp;y=&quot;2&quot;"' in digest.html
    assert "<b>CC</b>" in digest.text


def test_sorting_is_deterministic_regardless_of_input_order():
    agendas = [
        _agenda(agenda_id="B", meeting_date="2026-12-22"),
        _agenda(agenda_id="C", meeting_date="2026-12-20"),
        _agenda(agenda_id="A", meeting_date="2026-12-22"),
    ]
    deadlines = [
        _deadline(document_id="Z", close_date="2026-12-18"),
        _deadline(document_id="Y", close_date="2026-12-25"),
        _deadline(document_id="X", close_date="2026-12-18"),
    ]
    first = render_email_digest(agendas, deadlines, TODAY)
    second = render_email_digest(list(reversed(agendas)), list(reversed(deadlines)), TODAY)
    assert first == second
    text = first.text
    assert text.index("Agenda C ") < text.index("Agenda A ") < text.index("Agenda B ")
    assert text.index("- X:") < text.index("- Z:") < text.index("- Y:")
    assert "- X: closes 2026-12-18 (closes today)" in text
    assert "- Y: closes 2026-12-25 (7 days left)" in text


def test_deadline_window_excludes_closed_and_distant():
    deadlines = [
        _deadline(document_id="closed", close_date="2026-12-17"),
        _deadline(document_id="edge", close_date="2026-12-21"),
        _deadline(document_id="far", close_date="2026-12-22"),
    ]
    digest = render_email_digest([], deadlines, TODAY, window_days=3)
    assert "Comment deadlines within 3 days: 1 (2 outside window)" in digest.text
    assert "edge" in digest.text
    assert "closed" not in digest.text.replace("closes", "")
    assert "far" not in digest.text
    assert "<p>1 within 3 days (2 outside window)</p>" in digest.html


def test_zero_window_lists_only_today():
    deadlines = [_deadline(document_id="T", close_date="2026-12-18"), _deadline()]
    digest = render_email_digest([], deadlines, TODAY, window_days=0)
    assert "Comment deadlines within 0 days: 1 (1 outside window)" in digest.text


def test_empty_digest():
    digest = render_email_digest([], [], "2026-12-18")
    assert digest.subject == "Sunlight digest 2026-12-18: 0 agenda changes, 0 comment deadlines"
    assert digest.text == (
        "Sunlight digest for 2026-12-18\n"
        "\n"
        "Agenda changes: 0 changes across 0 agendas "
        "(added 0, removed 0, modified 0, reordered 0)\n"
        "\n"
        "Comment deadlines within 7 days: 0 (0 outside window)\n"
    )
    assert "<ul>" not in digest.html


def test_agendas_without_changes_are_omitted():
    unchanged = _agenda(agenda_id="QUIET", added=[], removed=[])
    digest = render_email_digest([unchanged, _agenda()], [], TODAY)
    assert "QUIET" not in digest.text
    assert "across 1 agenda " in digest.text


def test_totals_across_agendas():
    agendas = [
        _agenda(agenda_id="A", added=["1"], removed=[], modified=["2", "3"]),
        _agenda(agenda_id="B", added=[], removed=["4"], reordered=["5"]),
    ]
    digest = render_email_digest(agendas, [], TODAY)
    assert "5 changes across 2 agendas (added 1, removed 1, modified 2, reordered 1)" in digest.text
    assert "  Modified (2): 2, 3" in digest.text
    assert "  Reordered (1): 5" in digest.text


def test_missing_official_url_is_reported_not_invented():
    digest = render_email_digest(
        [_agenda(official_url=None)], [_deadline(official_url=None)], TODAY
    )
    assert digest.text.count("Official URL: not published") == 2
    assert "<a " not in digest.html


def test_duplicate_ids_within_a_change_list_collapse():
    digest = render_email_digest([_agenda(added=["1", "1"], removed=[])], [], TODAY)
    assert "  Added (1): 1\n" in digest.text


def test_identical_records_collapse_and_conflicts_raise():
    digest = render_email_digest([_agenda(), _agenda()], [_deadline(), _deadline()], TODAY)
    assert "1 agenda " in digest.text
    assert "within 7 days: 1 " in digest.text
    with pytest.raises(ValueError, match="conflicting"):
        render_email_digest([_agenda(), _agenda(added=["X"])], [], TODAY)
    with pytest.raises(ValueError, match="conflicting"):
        render_email_digest([], [_deadline(), _deadline(close_date="2026-12-20")], TODAY)


def test_accepts_date_objects_and_generators():
    digest = render_email_digest(
        (a for a in [_agenda(meeting_date=date(2026, 12, 21))]),
        (d for d in [_deadline(close_date=date(2026, 12, 19))]),
        TODAY,
    )
    assert digest == render_email_digest([_agenda()], [_deadline()], "2026-12-18")


@pytest.mark.parametrize(
    "kwargs, match",
    [
        ({"agenda_changes": "nope"}, "agenda_changes"),
        ({"agenda_changes": [42]}, r"agenda_changes\[0\]"),
        ({"agenda_changes": [_agenda(agenda_id="")]}, "agenda_id"),
        ({"agenda_changes": [_agenda(agenda_id="A\nB")]}, "control"),
        ({"agenda_changes": [_agenda(meeting_date="12/21/2026")]}, "meeting_date"),
        ({"agenda_changes": [_agenda(added="2026-101")]}, "added"),
        ({"agenda_changes": [_agenda(removed=[1])]}, r"removed\[0\]"),
        ({"agenda_changes": [_agenda(official_url="http://x.gov")]}, "https"),
        ({"agenda_changes": [_agenda(official_url="javascript:alert(1)")]}, "https"),
        ({"comment_deadlines": {"document_id": "X"}}, "comment_deadlines"),
        ({"comment_deadlines": [_deadline(document_id=None)]}, "document_id"),
        ({"comment_deadlines": [_deadline(close_date="soon")]}, "close_date"),
        ({"comment_deadlines": [_deadline(official_url="https://")]}, "https"),
        ({"digest_date": datetime(2026, 12, 18, 12)}, "digest_date"),
        ({"digest_date": "tomorrow"}, "digest_date"),
        ({"window_days": -1}, "window_days"),
        ({"window_days": True}, "window_days"),
        ({"window_days": 1.5}, "window_days"),
    ],
)
def test_invalid_input_raises(kwargs, match):
    args = {"agenda_changes": [], "comment_deadlines": [], "digest_date": TODAY, **kwargs}
    window = args.pop("window_days", 7)
    with pytest.raises(ValueError, match=match):
        render_email_digest(
            args["agenda_changes"], args["comment_deadlines"], args["digest_date"],
            window_days=window,
        )


def test_singular_window_label():
    digest = render_email_digest([], [_deadline()], TODAY, window_days=1)
    assert "Comment deadlines within 1 day: 1 (0 outside window)" in digest.text
