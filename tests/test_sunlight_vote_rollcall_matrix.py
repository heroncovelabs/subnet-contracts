"""Deterministic tests for roll-call vote matrices."""

import pytest

from subnet_contracts.sunlight.vote_rollcall_matrix import (
    VOTE_VALUES,
    RollCallRecord,
    build_vote_matrix,
    render_rollcall_html,
    render_rollcall_markdown,
)

MINUTES = "https://city.example.gov/minutes/2026-03-04.pdf"


def _record(**overrides):
    fields = {
        "body": "City Council",
        "matter_id": "ORD-2026-14",
        "minutes_url": MINUTES,
        "votes": {"Alvarez": "aye", "Brooks": "no", "Chen": "excused"},
        "reported_tally": {"yea": 1, "nay": 1, "absent": 1},
    }
    fields.update(overrides)
    return RollCallRecord(**fields)


# --- matrix building --------------------------------------------------------


def test_single_verified_roll_call():
    matrix = build_vote_matrix([_record()])
    assert matrix == {
        "bodies": [
            {
                "body": "City Council",
                "members": ["Alvarez", "Brooks", "Chen"],
                "matters": [
                    {
                        "matter_id": "ORD-2026-14",
                        "minutes_url": MINUTES,
                        "votes": {"Alvarez": "yea", "Brooks": "nay", "Chen": "absent"},
                        "counted": {"yea": 1, "nay": 1, "abstain": 0, "absent": 1, "recused": 0},
                        "reported": {"yea": 1, "nay": 1, "absent": 1},
                        "status": "verified",
                        "discrepancies": [],
                    }
                ],
            }
        ],
        "discrepancy_count": 0,
    }


def test_groups_by_body_and_matter_in_sorted_order():
    records = [
        _record(body="Planning Board", matter_id="PB-2", votes={"Diaz": "yea"}, reported_tally=None),
        _record(matter_id="RES-9", votes={"Brooks": "yea", "Evans": "abstain"}, reported_tally=None),
        _record(),
        _record(body="Planning Board", matter_id="PB-1", votes={"Diaz": "nay"}, reported_tally=None),
    ]
    matrix = build_vote_matrix(records)
    assert [body["body"] for body in matrix["bodies"]] == ["City Council", "Planning Board"]
    council, board = matrix["bodies"]
    assert council["members"] == ["Alvarez", "Brooks", "Chen", "Evans"]
    assert [row["matter_id"] for row in council["matters"]] == ["ORD-2026-14", "RES-9"]
    assert council["matters"][1]["votes"] == {
        "Alvarez": None,
        "Brooks": "yea",
        "Chen": None,
        "Evans": "abstain",
    }
    assert [row["matter_id"] for row in board["matters"]] == ["PB-1", "PB-2"]


def test_same_matter_id_in_different_bodies_is_allowed():
    matrix = build_vote_matrix([_record(), _record(body="County Commission")])
    assert [body["body"] for body in matrix["bodies"]] == ["City Council", "County Commission"]


def test_output_is_independent_of_input_order():
    records = [
        _record(),
        _record(matter_id="RES-9", votes={"Brooks": "recused"}),
        _record(body="Planning Board", votes={"Diaz": "yea"}),
    ]
    assert build_vote_matrix(records) == build_vote_matrix(list(reversed(records)))


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Yea", "yea"),
        ("AYE", "yea"),
        ("yes", "yea"),
        ("Y", "yea"),
        ("Nay", "nay"),
        ("no", "nay"),
        ("abstained", "abstain"),
        ("Abstention", "abstain"),
        ("excused", "absent"),
        ("Not Present", "absent"),
        ("not_present", "absent"),
        ("not-present", "absent"),
        ("recuse", "recused"),
        (" Recusal ", "recused"),
    ],
)
def test_vote_aliases_normalize(raw, expected):
    matrix = build_vote_matrix([_record(votes={"Alvarez": raw}, reported_tally=None)])
    assert matrix["bodies"][0]["matters"][0]["votes"] == {"Alvarez": expected}


def test_whitespace_in_names_is_collapsed():
    record = _record(body="  City   Council ", matter_id=" ORD-1 ", votes={" Ana  Alvarez ": "yea"},
                     reported_tally=None)
    body = build_vote_matrix([record])["bodies"][0]
    assert body["body"] == "City Council"
    assert body["members"] == ["Ana Alvarez"]
    assert body["matters"][0]["matter_id"] == "ORD-1"


def test_all_vote_values_are_counted():
    votes = {f"Member {i}": vote for i, vote in enumerate(VOTE_VALUES)}
    tally = {vote: 1 for vote in VOTE_VALUES}
    row = build_vote_matrix([_record(votes=votes, reported_tally=tally)])["bodies"][0]["matters"][0]
    assert row["counted"] == tally
    assert row["status"] == "verified"


def test_empty_records_produce_empty_matrix():
    assert build_vote_matrix([]) == {"bodies": [], "discrepancy_count": 0}


def test_accepts_generator_input():
    matrix = build_vote_matrix(record for record in [_record()])
    assert len(matrix["bodies"]) == 1


# --- tally verification -----------------------------------------------------


def test_discrepancy_is_flagged_with_details():
    record = _record(reported_tally={"aye": 2, "nay": 1, "absent": 0})
    matrix = build_vote_matrix([record])
    row = matrix["bodies"][0]["matters"][0]
    assert row["status"] == "discrepancy"
    assert row["reported"] == {"yea": 2, "nay": 1, "absent": 0}
    assert row["discrepancies"] == [
        {"vote": "yea", "reported": 2, "counted": 1},
        {"vote": "absent", "reported": 0, "counted": 1},
    ]
    assert matrix["discrepancy_count"] == 1


def test_discrepancy_count_spans_bodies():
    records = [
        _record(reported_tally={"yea": 3}),
        _record(body="Planning Board", reported_tally={"nay": 0}),
        _record(matter_id="RES-9"),
    ]
    assert build_vote_matrix(records)["discrepancy_count"] == 2


def test_only_reported_categories_are_compared():
    row = build_vote_matrix([_record(reported_tally={"yea": 1})])["bodies"][0]["matters"][0]
    assert row["status"] == "verified"
    assert row["reported"] == {"yea": 1}


def test_reported_zero_for_category_with_no_votes_verifies():
    row = build_vote_matrix([_record(reported_tally={"recused": 0, "yea": 1})])["bodies"][0]["matters"][0]
    assert row["status"] == "verified"
    assert list(row["reported"]) == ["yea", "recused"]


def test_missing_tally_is_unreported():
    row = build_vote_matrix([_record(reported_tally=None)])["bodies"][0]["matters"][0]
    assert row["status"] == "unreported"
    assert row["reported"] is None
    assert row["discrepancies"] == []


def test_empty_reported_tally_is_verified_against_nothing():
    row = build_vote_matrix([_record(reported_tally={})])["bodies"][0]["matters"][0]
    assert row["status"] == "verified"
    assert row["reported"] == {}


# --- validation -------------------------------------------------------------


@pytest.mark.parametrize(
    ("overrides", "error", "match"),
    [
        ({"body": "  "}, ValueError, "body"),
        ({"body": 7}, TypeError, "body"),
        ({"matter_id": ""}, ValueError, "matter_id"),
        ({"matter_id": None}, TypeError, "matter_id"),
        ({"votes": {}}, ValueError, "at least one"),
        ({"votes": [("Alvarez", "yea")]}, TypeError, "mapping"),
        ({"votes": {"Alvarez": "maybe"}}, ValueError, "unrecognized vote"),
        ({"votes": {"Alvarez": 1}}, TypeError, "string"),
        ({"votes": {" ": "yea"}}, ValueError, "blank"),
        ({"votes": {"Ana  Lee": "yea", "Ana Lee": "nay"}}, ValueError, "duplicate member"),
        ({"reported_tally": [1, 2]}, TypeError, "mapping"),
        ({"reported_tally": {"present": 1}}, ValueError, "unrecognized vote"),
        ({"reported_tally": {"yea": -1}}, ValueError, "negative"),
        ({"reported_tally": {"yea": True}}, TypeError, "integer"),
        ({"reported_tally": {"yea": 1.0}}, TypeError, "integer"),
        ({"reported_tally": {"yea": 1, "aye": 1}}, ValueError, "duplicate count"),
        ({"minutes_url": "ftp://city.example.gov/m.pdf"}, ValueError, "http"),
        ({"minutes_url": "/minutes/m.pdf"}, ValueError, "http"),
        ({"minutes_url": "javascript:alert(1)"}, ValueError, "http"),
        ({"minutes_url": "https://city.example.gov/a b.pdf"}, ValueError, "whitespace"),
        ({"minutes_url": 'https://city.example.gov/"x"'}, ValueError, "quotes"),
        ({"minutes_url": ""}, ValueError, "blank"),
    ],
)
def test_invalid_records_are_rejected(overrides, error, match):
    with pytest.raises(error, match=match):
        build_vote_matrix([_record(**overrides)])


def test_duplicate_matter_in_same_body_is_rejected():
    with pytest.raises(ValueError, match="duplicate roll call"):
        build_vote_matrix([_record(), _record(matter_id=" ORD-2026-14 ")])


def test_non_record_entries_are_rejected():
    with pytest.raises(TypeError, match=r"records\[0\]"):
        build_vote_matrix([{"body": "City Council"}])


@pytest.mark.parametrize("records", ["abc", b"abc", {"a": 1}])
def test_non_iterable_of_records_is_rejected(records):
    with pytest.raises(TypeError, match="iterable"):
        build_vote_matrix(records)


def test_record_is_immutable():
    record = _record()
    with pytest.raises(AttributeError):
        record.body = "Other"


# --- rendering --------------------------------------------------------------


def test_markdown_table_exact_output():
    records = [
        _record(),
        _record(matter_id="RES-9", votes={"Alvarez": "yea", "Brooks": "yea"},
                reported_tally={"yea": 3}),
        _record(matter_id="RES-10", votes={"Chen": "recused"}, reported_tally=None),
    ]
    assert render_rollcall_markdown(build_vote_matrix(records)) == (
        "## City Council\n"
        "\n"
        "| Matter | Alvarez | Brooks | Chen | Yea | Nay | Abstain | Absent | Recused"
        " | Tally check | Minutes |\n"
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |\n"
        "| ORD-2026-14 | Yea | Nay | Absent | 1 | 1 | 0 | 1 | 0 | Matches reported tally"
        f" | [Official minutes](<{MINUTES}>) |\n"
        "| RES-10 | Not recorded | Not recorded | Recused | 0 | 0 | 0 | 0 | 1"
        f" | No tally reported in minutes | [Official minutes](<{MINUTES}>) |\n"
        "| RES-9 | Yea | Yea | Not recorded | 2 | 0 | 0 | 0 | 0"
        f" | DISCREPANCY: Yea reported 3, recorded 2 | [Official minutes](<{MINUTES}>) |\n"
    )


def test_markdown_escapes_special_characters():
    record = _record(body="Board | #1", matter_id="A*B_[x]", votes={"O`Neil": "yea"},
                     minutes_url="https://city.example.gov/m?a=1|2", reported_tally=None)
    text = render_rollcall_markdown(build_vote_matrix([record]))
    assert "## Board \\| \\#1" in text
    assert "| A\\*B\\_\\[x\\] |" in text
    assert "O\\`Neil" in text
    assert "(<https://city.example.gov/m?a=1%7C2>)" in text


def test_markdown_separates_bodies():
    records = [_record(), _record(body="Planning Board", votes={"Diaz": "yea"})]
    text = render_rollcall_markdown(build_vote_matrix(records))
    assert text.index("## City Council") < text.index("## Planning Board")
    assert "|\n\n## Planning Board\n" in text


def test_html_table_exact_output():
    record = _record(reported_tally={"yea": 2, "nay": 1, "absent": 1})
    assert render_rollcall_html(build_vote_matrix([record])) == (
        '<section class="rollcall-body">\n'
        "<h2>City Council</h2>\n"
        '<table class="rollcall">\n'
        '<thead><tr><th scope="col">Matter</th><th scope="col">Alvarez</th>'
        '<th scope="col">Brooks</th><th scope="col">Chen</th><th scope="col">Yea</th>'
        '<th scope="col">Nay</th><th scope="col">Abstain</th><th scope="col">Absent</th>'
        '<th scope="col">Recused</th><th scope="col">Tally check</th>'
        '<th scope="col">Minutes</th></tr></thead>\n'
        "<tbody>\n"
        '<tr class="rollcall-discrepancy"><th scope="row">ORD-2026-14</th>'
        "<td>Yea</td><td>Nay</td><td>Absent</td><td>1</td><td>1</td><td>0</td><td>1</td>"
        "<td>0</td><td>DISCREPANCY: Yea reported 2, recorded 1</td>"
        f'<td><a href="{MINUTES}">Official minutes</a></td></tr>\n'
        "</tbody>\n"
        "</table>\n"
        "</section>\n"
    )


def test_html_escapes_text_and_url():
    record = _record(body="<b>Council</b>", matter_id="A&B", votes={"<script>": "yea"},
                     minutes_url="https://city.example.gov/m?a=1&b='2'", reported_tally=None)
    text = render_rollcall_html(build_vote_matrix([record]))
    assert "<h2>&lt;b&gt;Council&lt;/b&gt;</h2>" in text
    assert '<th scope="row">A&amp;B</th>' in text
    assert "&lt;script&gt;" in text
    assert "<script>" not in text
    assert 'href="https://city.example.gov/m?a=1&amp;b=&#x27;2&#x27;"' in text


def test_html_row_class_reflects_status():
    records = [
        _record(),
        _record(matter_id="RES-9", reported_tally=None),
        _record(matter_id="RES-10", reported_tally={"yea": 0}),
    ]
    text = render_rollcall_html(build_vote_matrix(records))
    assert text.count('class="rollcall-verified"') == 1
    assert text.count('class="rollcall-unreported"') == 1
    assert text.count('class="rollcall-discrepancy"') == 1


def test_renderers_handle_empty_matrix():
    matrix = build_vote_matrix([])
    assert render_rollcall_markdown(matrix) == "No roll-call votes recorded.\n"
    assert render_rollcall_html(matrix) == "<p>No roll-call votes recorded.</p>\n"


def test_rendering_is_deterministic():
    records = [_record(), _record(body="Planning Board", votes={"Diaz": "nay"})]
    matrix = build_vote_matrix(records)
    assert render_rollcall_html(matrix) == render_rollcall_html(build_vote_matrix(records[::-1]))
    assert render_rollcall_markdown(matrix) == render_rollcall_markdown(
        build_vote_matrix(records[::-1])
    )
