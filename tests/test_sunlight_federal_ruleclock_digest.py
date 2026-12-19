import dataclasses

import pytest

from subnet_contracts.sunlight.federal_ruleclock_digest import (
    RuleClockNotice,
    build_ruleclock_digest,
)

NOW = "2026-12-19T12:00:00Z"


def _notice(**overrides):
    fields = {
        "document_number": "2026-24512",
        "title": "Water Quality Standards for Coastal Waters",
        "document_type": "proposed_rule",
        "agencies": ["Environmental Protection Agency"],
        "publication_date": "2026-11-02",
        "comments_close_on": "2026-12-31",
        "cfr_titles": [40],
        "docket_ids": ["EPA-HQ-OW-2026-0101"],
    }
    fields.update(overrides)
    return RuleClockNotice(**fields)


def _numbers(digest):
    return [entry["document_number"] for entry in digest["entries"]]


def test_notice_normalises_fields():
    notice = _notice(
        document_type="Interim Final Rule",
        title="  Spaced   out\ntitle ",
        agencies=["Treasury Department", "Internal Revenue Service", "Treasury Department"],
        cfr_titles=[26, 31, 26],
        docket_ids=["IRS-2026-0002", "IRS-2026-0001"],
    )
    assert notice.document_type == "interim_final_rule"
    assert notice.title == "Spaced out title"
    assert notice.agencies == ("Internal Revenue Service", "Treasury Department")
    assert notice.cfr_titles == (26, 31)
    assert notice.docket_ids == ("IRS-2026-0001", "IRS-2026-0002")
    with pytest.raises(dataclasses.FrozenInstanceError):
        notice.title = "changed"


@pytest.mark.parametrize(
    "overrides, message",
    [
        ({"document_number": " "}, "document_number"),
        ({"title": None}, "title"),
        ({"agencies": []}, "agencies"),
        ({"agencies": "EPA"}, "agencies"),
        ({"publication_date": "11/02/2026"}, "publication_date"),
        ({"comments_close_on": "2026-02-30"}, "comments_close_on"),
        ({"cfr_titles": [0]}, "cfr_titles"),
        ({"cfr_titles": [51]}, "cfr_titles"),
        ({"cfr_titles": [True]}, "cfr_titles"),
        ({"cfr_titles": ["40"]}, "cfr_titles"),
        ({"docket_ids": [""]}, "docket_ids"),
    ],
)
def test_notice_rejects_invalid_fields(overrides, message):
    with pytest.raises(ValueError, match=message):
        _notice(**overrides)


def test_close_date_is_end_of_day_eastern_in_utc():
    winter = build_ruleclock_digest([_notice(comments_close_on="2026-12-31")], now_iso=NOW)
    summer = build_ruleclock_digest([_notice(comments_close_on="2027-07-01")], now_iso=NOW)
    assert winter["entries"][0]["comment_close_utc"] == "2027-01-01T04:59:59Z"
    assert summer["entries"][0]["comment_close_utc"] == "2027-07-02T03:59:59Z"


def test_dst_boundaries_use_us_rules():
    digest = build_ruleclock_digest(
        [
            _notice(document_number="a", comments_close_on="2027-03-13"),
            _notice(document_number="b", comments_close_on="2027-03-14"),
            _notice(document_number="c", comments_close_on="2027-11-06"),
            _notice(document_number="d", comments_close_on="2027-11-07"),
        ],
        now_iso=NOW,
    )
    closes = {entry["document_number"]: entry["comment_close_utc"] for entry in digest["entries"]}
    assert closes == {
        "a": "2027-03-14T04:59:59Z",
        "b": "2027-03-15T03:59:59Z",
        "c": "2027-11-07T03:59:59Z",
        "d": "2027-11-08T04:59:59Z",
    }


def test_urgency_levels_and_ordering():
    notices = [
        _notice(document_number="open", comments_close_on="2027-01-31"),
        _notice(document_number="closed", comments_close_on="2026-12-18"),
        _notice(document_number="none", comments_close_on=None),
        _notice(document_number="soon", comments_close_on="2026-12-24"),
        _notice(document_number="urgent", comments_close_on="2026-12-20"),
    ]
    digest = build_ruleclock_digest(notices, now_iso=NOW)
    assert _numbers(digest) == ["urgent", "soon", "open", "none", "closed"]
    urgency = {entry["document_number"]: entry["urgency"] for entry in digest["entries"]}
    assert urgency == {
        "urgent": "urgent",
        "soon": "closing_soon",
        "open": "open",
        "none": "no_deadline",
        "closed": "closed",
    }
    assert digest["counts"] == {
        "urgent": 1,
        "closing_soon": 1,
        "open": 1,
        "no_deadline": 1,
        "closed": 1,
    }
    by_number = {entry["document_number"]: entry for entry in digest["entries"]}
    # 2026-12-20 23:59:59 EST is 2026-12-21T04:59:59Z.
    assert by_number["urgent"]["seconds_remaining"] == 147_599
    assert by_number["none"]["seconds_remaining"] is None
    assert by_number["closed"]["seconds_remaining"] < 0


def test_urgency_thresholds_are_inclusive():
    # 2026-12-21T04:59:59Z close: exactly 48 hours and exactly 7 days before.
    close = "2026-12-20"
    at_48h = build_ruleclock_digest([_notice(comments_close_on=close)], now_iso="2026-12-19T04:59:59Z")
    past_48h = build_ruleclock_digest([_notice(comments_close_on=close)], now_iso="2026-12-19T04:59:58Z")
    at_7d = build_ruleclock_digest([_notice(comments_close_on=close)], now_iso="2026-12-14T04:59:59Z")
    past_7d = build_ruleclock_digest([_notice(comments_close_on=close)], now_iso="2026-12-14T04:59:58Z")
    at_close = build_ruleclock_digest([_notice(comments_close_on=close)], now_iso="2026-12-21T04:59:59Z")
    after = build_ruleclock_digest([_notice(comments_close_on=close)], now_iso="2026-12-21T05:00:00Z")
    assert at_48h["entries"][0]["urgency"] == "urgent"
    assert past_48h["entries"][0]["urgency"] == "closing_soon"
    assert at_7d["entries"][0]["urgency"] == "closing_soon"
    assert past_7d["entries"][0]["urgency"] == "open"
    assert at_close["entries"][0]["urgency"] == "urgent"
    assert at_close["entries"][0]["seconds_remaining"] == 0
    assert after["entries"][0]["urgency"] == "closed"


def test_ties_break_by_close_then_document_number():
    notices = [
        _notice(document_number="2026-3", comments_close_on="2027-02-01"),
        _notice(document_number="2026-2", comments_close_on="2027-01-15"),
        _notice(document_number="2026-1", comments_close_on="2027-02-01"),
    ]
    digest = build_ruleclock_digest(notices, now_iso=NOW)
    assert _numbers(digest) == ["2026-2", "2026-1", "2026-3"]
    assert build_ruleclock_digest(list(reversed(notices)), now_iso=NOW) == digest


def test_only_proposed_interim_final_and_notices_are_included():
    notices = [
        _notice(document_number="pr", document_type="Proposed Rule"),
        _notice(document_number="ifr", document_type="interim-final-rule"),
        _notice(document_number="n", document_type="NOTICE"),
        _notice(document_number="final", document_type="Rule"),
        _notice(document_number="pres", document_type="Presidential Document"),
    ]
    digest = build_ruleclock_digest(notices, now_iso=NOW)
    assert sorted(_numbers(digest)) == ["ifr", "n", "pr"]
    labels = {entry["document_number"]: entry["document_type_label"] for entry in digest["entries"]}
    assert labels == {"pr": "Proposed Rule", "ifr": "Interim Final Rule", "n": "Notice"}


def test_agency_and_cfr_title_filters():
    notices = [
        _notice(document_number="epa", agencies=["Environmental Protection Agency"], cfr_titles=[40]),
        _notice(document_number="faa", agencies=["Federal Aviation Administration"], cfr_titles=[14]),
        _notice(
            document_number="joint",
            agencies=["Federal Aviation Administration", "Environmental Protection Agency"],
            cfr_titles=[14, 40],
        ),
        _notice(document_number="untitled", agencies=["Environmental Protection Agency"], cfr_titles=[]),
    ]
    by_agency = build_ruleclock_digest(
        notices, now_iso=NOW, agencies=["  environmental PROTECTION agency "]
    )
    assert sorted(_numbers(by_agency)) == ["epa", "joint", "untitled"]
    by_title = build_ruleclock_digest(notices, now_iso=NOW, cfr_titles=[14])
    assert sorted(_numbers(by_title)) == ["faa", "joint"]
    both = build_ruleclock_digest(
        notices, now_iso=NOW, agencies=["Environmental Protection Agency"], cfr_titles=[14]
    )
    assert _numbers(both) == ["joint"]
    nothing = build_ruleclock_digest(notices, now_iso=NOW, agencies=[])
    assert nothing["entries"] == []


def test_filter_arguments_are_validated():
    with pytest.raises(ValueError, match="agencies"):
        build_ruleclock_digest([], now_iso=NOW, agencies="EPA")
    with pytest.raises(ValueError, match="cfr_titles"):
        build_ruleclock_digest([], now_iso=NOW, cfr_titles=[99])


@pytest.mark.parametrize("now_iso", ["2026-12-19T12:00:00", "not a date", "", None])
def test_now_iso_must_be_offset_aware_timestamp(now_iso):
    with pytest.raises(ValueError, match="now_iso"):
        build_ruleclock_digest([_notice()], now_iso=now_iso)


def test_now_iso_offsets_are_converted_to_utc():
    utc = build_ruleclock_digest([_notice()], now_iso=NOW)
    offset = build_ruleclock_digest([_notice()], now_iso="2026-12-19T07:00:00.750-05:00")
    assert offset["generated_at"] == "2026-12-19T12:00:00Z"
    assert offset == utc


def test_rejects_duplicates_and_foreign_records():
    with pytest.raises(ValueError, match="duplicate"):
        build_ruleclock_digest([_notice(), _notice()], now_iso=NOW)
    with pytest.raises(ValueError, match="RuleClockNotice"):
        build_ruleclock_digest([{"document_number": "x"}], now_iso=NOW)


def test_links_point_to_federal_register_and_regulations_gov():
    notice = _notice(docket_ids=["EPA-HQ-OW-2026-0101", "EPA HQ/2"])
    entry = build_ruleclock_digest([notice], now_iso=NOW)["entries"][0]
    assert entry["federal_register_url"] == "https://www.federalregister.gov/d/2026-24512"
    assert entry["dockets"] == [
        {"docket_id": "EPA HQ/2", "url": "https://www.regulations.gov/docket/EPA%20HQ%2F2"},
        {
            "docket_id": "EPA-HQ-OW-2026-0101",
            "url": "https://www.regulations.gov/docket/EPA-HQ-OW-2026-0101",
        },
    ]


def test_markdown_bulletin():
    notices = [
        _notice(),
        _notice(
            document_number="2026-30001",
            title="Hours of Service",
            document_type="notice",
            agencies=["Federal Motor Carrier Safety Administration"],
            comments_close_on=None,
            cfr_titles=[],
            docket_ids=[],
        ),
    ]
    markdown = build_ruleclock_digest(notices, now_iso=NOW)["markdown"]
    assert markdown == (
        "# RuleClock bulletin\n"
        "\n"
        "Generated 2026-12-19T12:00:00Z. 2 documents: 1 comment period open, "
        "1 no comment deadline listed.\n"
        "\n"
        "## Comment period open\n"
        "\n"
        "- [Water Quality Standards for Coastal Waters]"
        "(https://www.federalregister.gov/d/2026-24512)\n"
        "  - Proposed Rule \\| FR Doc. 2026-24512 \\| published 2026-11-02 \\| "
        "Agencies: Environmental Protection Agency \\| CFR titles: 40\n"
        "  - Comments close 2026-12-31 11:59:59 PM ET (2027-01-01T04:59:59Z); "
        "12d 16h 59m remaining\n"
        "  - Regulations.gov docket: [EPA-HQ-OW-2026-0101]"
        "(https://www.regulations.gov/docket/EPA-HQ-OW-2026-0101)\n"
        "\n"
        "## No comment deadline listed\n"
        "\n"
        "- [Hours of Service](https://www.federalregister.gov/d/2026-30001)\n"
        "  - Notice \\| FR Doc. 2026-30001 \\| published 2026-11-02 \\| "
        "Agencies: Federal Motor Carrier Safety Administration\n"
        "  - No comment deadline listed\n"
    )


def test_markdown_escapes_titles_and_reports_closed():
    notice = _notice(title="Rule [draft] *bold* <b>", comments_close_on="2026-12-01")
    markdown = build_ruleclock_digest([notice], now_iso=NOW)["markdown"]
    assert "[Rule \\[draft\\] \\*bold\\* \\<b\\>](" in markdown
    assert "## Comment period closed" in markdown
    assert "(2026-12-02T04:59:59Z); comment period closed" in markdown
    assert "remaining" not in markdown


def test_html_bulletin_escapes_and_links():
    notice = _notice(title='Fees & "Charges" <script>', docket_ids=["EPA-HQ-OW-2026-0101"])
    page = build_ruleclock_digest([notice], now_iso=NOW)["html"]
    assert page.startswith('<section class="ruleclock-bulletin">\n<h1>RuleClock bulletin</h1>\n')
    assert page.endswith("</section>\n")
    assert "<script>" not in page
    assert (
        '<a href="https://www.federalregister.gov/d/2026-24512">'
        "Fees &amp; &quot;Charges&quot; &lt;script&gt;</a>"
    ) in page
    assert (
        '<a href="https://www.regulations.gov/docket/EPA-HQ-OW-2026-0101">'
        "EPA-HQ-OW-2026-0101</a>"
    ) in page
    assert "<h2>Comment period open</h2>" in page
    assert '<ul class="ruleclock-open">' in page


def test_empty_digest():
    digest = build_ruleclock_digest([], now_iso=NOW)
    assert digest["entries"] == []
    assert set(digest["counts"].values()) == {0}
    assert digest["markdown"] == (
        "# RuleClock bulletin\n\nGenerated 2026-12-19T12:00:00Z. 0 documents.\n\n"
        "No matching documents.\n"
    )
    assert "<p>No matching documents.</p>" in digest["html"]


def test_bulletin_is_strictly_factual():
    digest = build_ruleclock_digest([_notice()], now_iso=NOW)
    text = (digest["markdown"] + digest["html"]).lower()
    for word in ("should", "recommend", "urge", "oppose", "support", "bad", "good"):
        assert word not in text


def test_digest_is_deterministic():
    notices = [
        _notice(document_number=f"2026-{index}", comments_close_on=f"2027-01-{index:02d}")
        for index in range(1, 6)
    ]
    first = build_ruleclock_digest(notices, now_iso=NOW)
    second = build_ruleclock_digest(iter(reversed(notices)), now_iso=NOW)
    assert first == second
