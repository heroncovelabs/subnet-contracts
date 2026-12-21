import re
from datetime import date, datetime, timedelta, timezone

import pytest

from subnet_contracts.sunlight.state_pilots_portal_builder import (
    DEFAULT_TITLE,
    OFFICIAL_LINKS,
    PILOT_STATES,
    build_state_pilots_portal,
)

AS_OF = "2026-12-01"


def _bill(bill_id="S1234", open=True, **overrides):
    base = {
        "bill_id": bill_id,
        "title": "An act relating to open meetings",
        "open": open,
        "status": "In committee",
        "status_date": "2026-11-20",
        "url": f"https://www.nysenate.gov/legislation/bills/2025/{bill_id}",
    }
    base.update(overrides)
    return base


def _event(event_date="2026-12-05", title="Senate session", **overrides):
    base = {"date": event_date, "title": title, "chamber": "senate"}
    base.update(overrides)
    return base


def _section(page, state):
    match = re.search(rf'<section id="state-{state.lower()}">(.*?)</section>', page, re.S)
    assert match, state
    return match.group(1)


def _part(section, heading):
    return section.split(f"<h3>{heading}</h3>", 1)[1].split("<h3>", 1)[0]


def _rows(fragment):
    body = fragment.split("<tbody>", 1)[1].split("</tbody>", 1)[0]
    return re.findall(r"<tr>.*?</tr>", body)


def test_standalone_document_structure():
    page = build_state_pilots_portal({}, AS_OF)
    assert page.startswith('<!DOCTYPE html>\n<html lang="en">')
    assert page.endswith("</html>\n")
    assert f"<title>{DEFAULT_TITLE}</title>" in page
    assert f"<h1>{DEFAULT_TITLE}</h1>" in page
    assert '<meta charset="utf-8">' in page
    assert "Content-Security-Policy" in page
    assert "<script" not in page
    assert '<time datetime="2026-12-01">2026-12-01</time>' in page


def test_all_four_states_rendered_in_locked_order_even_without_data():
    page = build_state_pilots_portal({}, AS_OF)
    assert PILOT_STATES == ("NY", "SC", "FL", "WY")
    ids = re.findall(r'<section id="state-(\w+)">', page)
    assert ids == ["ny", "sc", "fl", "wy"]
    nav = re.findall(r'<li><a href="#state-(\w+)">', page)
    assert nav == ["ny", "sc", "fl", "wy"]
    for state in PILOT_STATES:
        section = _section(page, state)
        assert "No upcoming calendar events." in section
        assert "No open bills." in section
        assert "No historical bills." in section
    assert "<h2>South Carolina (SC)</h2>" in page


def test_official_links_always_present_and_extra_links_appended():
    extra = {"label": "Committee schedule", "url": "https://wyoleg.gov/Committees/2026"}
    page = build_state_pilots_portal({"WY": {"links": [extra, extra]}}, AS_OF)
    for state in PILOT_STATES:
        section = _part(_section(page, state), "Official links")
        for label, url in OFFICIAL_LINKS[state]:
            assert f'<a href="{url}" rel="noopener">{label}</a>' in section
    wy = _part(_section(page, "WY"), "Official links")
    assert wy.count("Committee schedule") == 1
    assert wy.index("Wyoming Legislature") < wy.index("Committee schedule")


def test_bills_split_into_open_and_historical_sorted_by_recency():
    bills = [
        _bill("S1", open=True, status_date="2026-10-01"),
        _bill("S3", open=True, status_date="2026-11-15"),
        _bill("S2", open=True, status_date=None),
        _bill("A9", open=True, status_date="2026-11-15"),
        _bill("S7", open=False, status="Signed by governor", status_date="2025-06-30"),
    ]
    page = build_state_pilots_portal({"NY": {"bills": bills}}, AS_OF)
    section = _section(page, "NY")
    open_rows = _rows(_part(section, "Open bills"))
    order = [re.search(r">(\w+)</a>", row).group(1) for row in open_rows]
    assert order == ["A9", "S3", "S1", "S2"]
    historical = _rows(_part(section, "Historical bills"))
    assert len(historical) == 1
    assert "S7" in historical[0]
    assert "Signed by governor" in historical[0]
    assert '<time datetime="2025-06-30">2025-06-30</time>' in historical[0]
    assert "No open bills." in _section(page, "SC")


def test_bill_without_url_or_status_renders_plain_text():
    bill = {"bill_id": "H 3001", "title": "Budget", "open": False}
    page = build_state_pilots_portal({"SC": {"bills": [bill]}}, AS_OF)
    row = _rows(_part(_section(page, "SC"), "Historical bills"))[0]
    assert row == "<tr><td>H 3001</td><td>Budget</td><td></td><td></td></tr>"


def test_calendar_filters_past_events_and_sorts_soonest_first():
    events = [
        _event("2026-12-10", "Floor session"),
        _event("2026-11-30", "Already happened"),
        _event("2026-12-01", "Committee hearing", chamber="house", url="https://www.flsenate.gov/x"),
        _event("2026-12-10", "Budget hearing", chamber=None),
    ]
    page = build_state_pilots_portal({"FL": {"calendar": events}}, AS_OF)
    rows = _rows(_part(_section(page, "FL"), "Legislative calendar"))
    assert len(rows) == 3
    assert "Already happened" not in page
    assert "Committee hearing" in rows[0]
    assert '<a href="https://www.flsenate.gov/x" rel="noopener">Committee hearing</a>' in rows[0]
    assert "Budget hearing" in rows[1]
    assert "Floor session" in rows[2]


def test_as_of_accepts_date_and_aware_datetime():
    events = {"NY": {"calendar": [_event("2026-12-01")]}}
    from_date = build_state_pilots_portal(events, date(2026, 12, 1))
    from_str = build_state_pilots_portal(events, "2026-12-01T09:30:00Z")
    eastern = datetime(2026, 11, 30, 20, 0, tzinfo=timezone(timedelta(hours=-5)))
    from_dt = build_state_pilots_portal(events, eastern)
    assert from_date == from_str == from_dt
    with pytest.raises(ValueError, match="UTC offset"):
        build_state_pilots_portal(events, datetime(2026, 12, 1))
    with pytest.raises(ValueError, match="as_of"):
        build_state_pilots_portal(events, "not a date")


def test_state_codes_case_insensitive_and_validated():
    page = build_state_pilots_portal({" ny ": {"bills": [_bill()]}}, AS_OF)
    assert "S1234" in _section(page, "NY")
    with pytest.raises(ValueError, match="not a pilot state"):
        build_state_pilots_portal({"CA": {}}, AS_OF)
    with pytest.raises(ValueError, match="more than once"):
        build_state_pilots_portal({"NY": {}, "ny": {}}, AS_OF)
    with pytest.raises(ValueError, match="unknown keys"):
        build_state_pilots_portal({"NY": {"votes": []}}, AS_OF)
    with pytest.raises(ValueError, match="must be an object"):
        build_state_pilots_portal({"NY": ["bills"]}, AS_OF)
    with pytest.raises(ValueError, match="pilots"):
        build_state_pilots_portal([("NY", {})], AS_OF)


@pytest.mark.parametrize(
    "bill, message",
    [
        ({"title": "x", "open": True}, "bill_id: is required"),
        ({"bill_id": "S1", "open": True}, "title: is required"),
        ({"bill_id": "S1", "title": "x"}, "open: must be a boolean"),
        ({"bill_id": "S1", "title": "x", "open": "yes"}, "open: must be a boolean"),
        ({"bill_id": "S1", "title": "x", "open": True, "status_date": "soon"}, "ISO date"),
        ({"bill_id": "S1", "title": "x", "open": True, "url": "http://example.gov"}, "https"),
        ({"bill_id": "S1", "title": "x", "open": True, "url": "javascript:alert(1)"}, "https"),
        ({"bill_id": 7, "title": "x", "open": True}, "must be a string"),
    ],
)
def test_malformed_bills_rejected(bill, message):
    with pytest.raises(ValueError, match=message):
        build_state_pilots_portal({"NY": {"bills": [bill]}}, AS_OF)


def test_duplicate_bills_and_bad_collections_rejected():
    with pytest.raises(ValueError, match="duplicate bill S1"):
        build_state_pilots_portal({"NY": {"bills": [_bill("S1"), _bill("S1", open=False)]}}, AS_OF)
    with pytest.raises(ValueError, match="list of objects"):
        build_state_pilots_portal({"NY": {"bills": "S1"}}, AS_OF)
    with pytest.raises(ValueError, match=r"bills\[0\]: must be an object"):
        build_state_pilots_portal({"NY": {"bills": ["S1"]}}, AS_OF)
    with pytest.raises(ValueError, match="date: is required"):
        build_state_pilots_portal({"NY": {"calendar": [{"title": "x"}]}}, AS_OF)
    with pytest.raises(ValueError, match="url: is required"):
        build_state_pilots_portal({"NY": {"links": [{"label": "x"}]}}, AS_OF)


def test_values_are_html_escaped():
    bill = _bill("S1", title='<img src=x onerror="alert(1)"> & more',
                 url='https://example.gov/a?b=1&c="2"')
    page = build_state_pilots_portal({"NY": {"bills": [bill]}}, AS_OF, title="<Portal>")
    assert "<img" not in page
    assert "&lt;img src=x onerror=&quot;alert(1)&quot;&gt; &amp; more" in page
    assert 'href="https://example.gov/a?b=1&amp;c=&quot;2&quot;"' in page
    assert "<title>&lt;Portal&gt;</title>" in page


def test_title_whitespace_collapsed_and_empty_rejected():
    page = build_state_pilots_portal({}, AS_OF, title="  My   Portal ")
    assert "<h1>My Portal</h1>" in page
    with pytest.raises(ValueError, match="title"):
        build_state_pilots_portal({}, AS_OF, title="   ")


def test_output_is_deterministic_regardless_of_input_order():
    bills = [_bill("S1", status_date="2026-11-01"), _bill("S2", open=False), _bill("S3")]
    events = [_event("2026-12-03", "B"), _event("2026-12-02", "A")]
    first = build_state_pilots_portal({"NY": {"bills": bills, "calendar": events}, "WY": None}, AS_OF)
    second = build_state_pilots_portal(
        {"WY": {}, "NY": {"calendar": list(reversed(events)), "bills": list(reversed(bills))}}, AS_OF
    )
    assert first == second
    assert first == build_state_pilots_portal(
        {"NY": {"bills": bills, "calendar": events}, "WY": None}, AS_OF
    )
