import copy

import pytest

from subnet_contracts.sunlight.morning_briefing import (
    CLOSING_SOON_HOURS,
    render_citizen_briefing,
)

NOW = "2026-12-18T12:00:00Z"


def _agenda(**overrides):
    base = {
        "body": "Town Board",
        "meeting_date": "2026-12-21",
        "title": "Approve snow removal contract",
        "source_url": "https://tuxedogov.org/agendas/2026-12-21#item-4",
    }
    base.update(overrides)
    return base


def _exhibit(**overrides):
    base = {
        "title": "Exhibit B - Site plan",
        "filename": "exhibit-b.pdf",
        "replaced_at": "2026-12-18T03:15:00-05:00",
        "source_url": "https://tuxedogov.org/files/exhibit-b.pdf",
    }
    base.update(overrides)
    return base


def _delta(**overrides):
    base = {
        "kind": "tax_levy",
        "fund": "General fund",
        "fiscal_year": "2027",
        "before": 1_000_000,
        "after": 1_050_000,
        "source_url": "https://tuxedogov.org/budget/2027.pdf",
    }
    base.update(overrides)
    return base


def _window(**overrides):
    base = {
        "document_id": "EPA-HQ-OW-2026-0101-0001",
        "title": "Water Quality Standards for Coastal Waters",
        "agency": "Environmental Protection Agency",
        "closes_at": "2026-12-19T23:59:59-05:00",
        "comment_url": "https://www.regulations.gov/commenton/EPA-HQ-OW-2026-0101-0001",
    }
    base.update(overrides)
    return base


def _bundle(**overrides):
    base = {
        "generated_at": NOW,
        "jurisdictions": [
            {
                "id": "tuxedo-ny",
                "name": "Town of Tuxedo, NY",
                "agenda_items": [_agenda()],
                "replaced_exhibits": [_exhibit()],
                "budget_deltas": [_delta()],
            },
            {"id": "bluffton-sc", "name": "Town of Bluffton, SC"},
        ],
        "federal_comment_windows": [_window()],
    }
    base.update(overrides)
    return base


def test_full_briefing_layout():
    assert render_citizen_briefing(_bundle()) == (
        "Sunlight on Government - Morning Briefing\n"
        "As of 2026-12-18 12:00 UTC\n"
        "\n"
        "== Town of Tuxedo, NY ==\n"
        "New agenda items (1)\n"
        "  - Town Board, meeting 2026-12-21: Approve snow removal contract\n"
        "    Source: https://tuxedogov.org/agendas/2026-12-21#item-4\n"
        "\n"
        "Replaced PDF exhibits (1)\n"
        "  - Exhibit B - Site plan (exhibit-b.pdf) was replaced on 2026-12-18 08:15 UTC\n"
        "    Source: https://tuxedogov.org/files/exhibit-b.pdf\n"
        "\n"
        "Budget and tax levy changes (1)\n"
        "  - Tax levy, General fund, FY 2027: $1,000,000 -> $1,050,000 (up $50,000, +5.0%)\n"
        "    Source: https://tuxedogov.org/budget/2027.pdf\n"
        "\n"
        "== Town of Bluffton, SC ==\n"
        "No new activity.\n"
        "\n"
        "== Federal comment deadlines closing within 72 hours ==\n"
        "Closing soon (1)\n"
        "  - Environmental Protection Agency: Water Quality Standards for Coastal Waters"
        " (EPA-HQ-OW-2026-0101-0001)\n"
        "    Closes 2026-12-20 04:59 UTC, in 1 day 16 hours\n"
        "    Comment: https://www.regulations.gov/commenton/EPA-HQ-OW-2026-0101-0001\n"
    )


def test_output_is_deterministic_and_input_is_not_mutated():
    bundle = _bundle()
    snapshot = copy.deepcopy(bundle)
    assert render_citizen_briefing(bundle) == render_citizen_briefing(bundle)
    assert bundle == snapshot


def test_items_are_sorted_regardless_of_input_order():
    later = _agenda(meeting_date="2027-01-04", title="Adopt 2027 meeting calendar")
    earlier = _agenda(meeting_date="2026-12-20", title="Public hearing on zoning map")
    forward = _bundle()
    forward["jurisdictions"][0]["agenda_items"] = [earlier, later]
    backward = _bundle()
    backward["jurisdictions"][0]["agenda_items"] = [later, earlier]
    text = render_citizen_briefing(backward)
    assert text == render_citizen_briefing(forward)
    assert "New agenda items (2)" in text
    assert text.index("Public hearing on zoning map") < text.index("Adopt 2027 meeting calendar")


def test_jurisdiction_filter_keeps_requested_order_and_federal_section():
    text = render_citizen_briefing(_bundle(), jurisdiction_ids=["bluffton-sc", "tuxedo-ny"])
    assert text.index("Town of Bluffton, SC") < text.index("Town of Tuxedo, NY")

    only = render_citizen_briefing(_bundle(), jurisdiction_ids=["bluffton-sc"])
    assert "Town of Tuxedo" not in only
    assert "Town of Bluffton, SC" in only
    assert "Water Quality Standards" in only


def test_empty_filter_renders_only_federal_section():
    text = render_citizen_briefing(_bundle(), jurisdiction_ids=[])
    assert "Town of" not in text
    assert "Closing soon (1)" in text


@pytest.mark.parametrize(
    "ids, message",
    [
        (["nowhere"], "unknown jurisdictions"),
        (["tuxedo-ny", "tuxedo-ny"], "must not repeat"),
        ("tuxedo-ny", "not a string"),
        ([""], "non-empty string"),
    ],
)
def test_invalid_jurisdiction_filters(ids, message):
    with pytest.raises(ValueError, match=message):
        render_citizen_briefing(_bundle(), jurisdiction_ids=ids)


def test_budget_delta_formats_decrease_cents_and_zero_base():
    bundle = _bundle()
    bundle["jurisdictions"][0]["budget_deltas"] = [
        _delta(kind="budget", fund="Highway", before=200_000, after=150_000.5),
        _delta(kind="budget", fund="Parks", before=0, after=12_500),
        _delta(kind="budget", fund="Water", before=80_000, after=80_000),
    ]
    text = render_citizen_briefing(bundle)
    assert "Budget and tax levy changes (3)" in text
    assert "Budget, Highway, FY 2027: $200,000 -> $150,000.50 (down $49,999.50, -25.0%)" in text
    assert "Budget, Parks, FY 2027: $0 -> $12,500 (up $12,500)\n" in text
    assert "Budget, Water, FY 2027: $80,000 -> $80,000 (unchanged)" in text


def test_negative_amounts_are_formatted_with_sign():
    bundle = _bundle()
    bundle["jurisdictions"][0]["budget_deltas"] = [
        _delta(kind="budget", fund="Reserve", before=-1000, after=500)
    ]
    assert "-$1,000 -> $500 (up $1,500, +150.0%)" in render_citizen_briefing(bundle)


def test_federal_windows_outside_closing_soon_range_are_omitted():
    bundle = _bundle(
        federal_comment_windows=[
            _window(document_id="CLOSED", closes_at="2026-12-18T11:59:59Z"),
            _window(document_id="AT-NOW", closes_at=NOW),
            _window(document_id="FAR", closes_at="2026-12-21T12:00:01Z"),
            _window(document_id="EDGE", closes_at="2026-12-21T12:00:00Z"),
            _window(document_id="SOON", closes_at="2026-12-18T12:30:00Z"),
        ]
    )
    text = render_citizen_briefing(bundle)
    assert CLOSING_SOON_HOURS == 72
    for document_id in ("CLOSED", "AT-NOW", "FAR"):
        assert f"({document_id})" not in text
    assert "Closing soon (2)" in text
    assert "Closes 2026-12-21 12:00 UTC, in 3 days" in text
    assert "Closes 2026-12-18 12:30 UTC, in less than 1 hour" in text
    assert text.index("(SOON)") < text.index("(EDGE)")


def test_no_federal_windows_message():
    text = render_citizen_briefing(_bundle(federal_comment_windows=None))
    assert text.endswith(
        "== Federal comment deadlines closing within 72 hours ==\n"
        "No federal comment deadlines are closing soon.\n"
    )


def test_minimal_bundle():
    assert render_citizen_briefing({"generated_at": "2026-12-18T07:00:00-05:00"}) == (
        "Sunlight on Government - Morning Briefing\n"
        "As of 2026-12-18 12:00 UTC\n"
        "\n"
        "== Federal comment deadlines closing within 72 hours ==\n"
        "No federal comment deadlines are closing soon.\n"
    )


def test_whitespace_is_collapsed_and_unknown_keys_ignored():
    bundle = _bundle()
    bundle["jurisdictions"][0]["agenda_items"] = [
        _agenda(title="  Approve\n snow   removal ", internal_note="ignored")
    ]
    text = render_citizen_briefing(bundle)
    assert "meeting 2026-12-21: Approve snow removal\n" in text
    assert "ignored" not in text


@pytest.mark.parametrize(
    "mutate, message",
    [
        (lambda b: b.pop("generated_at"), "generated_at"),
        (lambda b: b.update(generated_at="2026-12-18T12:00:00"), "UTC offset"),
        (lambda b: b.update(generated_at="yesterday"), "ISO 8601 timestamp"),
        (lambda b: b.update(jurisdictions="tuxedo-ny"), "jurisdictions: must be a list"),
        (lambda b: b.update(jurisdictions=["tuxedo-ny"]), r"jurisdictions\[0\]: must be an object"),
        (
            lambda b: b["jurisdictions"].append({"id": "tuxedo-ny", "name": "Copy"}),
            "duplicate jurisdiction",
        ),
        (
            lambda b: b["jurisdictions"][0]["agenda_items"][0].update(meeting_date="12/21/2026"),
            r"agenda_items\[0\]\.meeting_date: must be an ISO 8601 date",
        ),
        (
            lambda b: b["jurisdictions"][0]["agenda_items"][0].update(
                source_url="ftp://tuxedogov.org/a"
            ),
            "source_url: must be an http",
        ),
        (
            lambda b: b["jurisdictions"][0]["replaced_exhibits"][0].pop("source_url"),
            r"replaced_exhibits\[0\]\.source_url",
        ),
        (
            lambda b: b["jurisdictions"][0]["budget_deltas"][0].update(kind="bond"),
            r"budget_deltas\[0\]\.kind",
        ),
        (
            lambda b: b["jurisdictions"][0]["budget_deltas"][0].update(after="1,050,000"),
            r"budget_deltas\[0\]\.after: must be a number",
        ),
        (
            lambda b: b["jurisdictions"][0]["budget_deltas"][0].update(before=True),
            r"budget_deltas\[0\]\.before: must be a number",
        ),
        (
            lambda b: b["jurisdictions"][0]["budget_deltas"][0].update(before=float("nan")),
            "must be finite",
        ),
        (
            lambda b: b["federal_comment_windows"][0].update(closes_at="2026-12-19"),
            "closes_at: must include a UTC offset",
        ),
        (
            lambda b: b["federal_comment_windows"][0].pop("comment_url"),
            "comment_url",
        ),
    ],
)
def test_malformed_input_raises_value_error(mutate, message):
    bundle = _bundle()
    mutate(bundle)
    with pytest.raises(ValueError, match=message):
        render_citizen_briefing(bundle)


def test_bundle_must_be_a_mapping():
    with pytest.raises(ValueError, match="pilot_bundle"):
        render_citizen_briefing(["not", "a", "bundle"])
