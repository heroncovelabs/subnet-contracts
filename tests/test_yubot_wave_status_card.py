import pytest

from subnet_contracts.yubot_wave_status_card import (
    STATUSES,
    render_wave_status_card,
    tally_wave_statuses,
    validate_wave_counts,
)


def test_statuses_are_in_reporting_order():
    assert STATUSES == ("active", "grading", "accepted", "rejected")


def test_validate_fills_missing_statuses_in_order():
    result = validate_wave_counts({"rejected": 2, "active": 1})
    assert list(result) == list(STATUSES)
    assert result == {"active": 1, "grading": 0, "accepted": 0, "rejected": 2}


def test_validate_does_not_mutate_input():
    counts = {"accepted": 4}
    validate_wave_counts(counts)
    assert counts == {"accepted": 4}


@pytest.mark.parametrize("counts", [None, [("active", 1)], "active"])
def test_validate_rejects_non_mappings(counts):
    with pytest.raises(TypeError, match="counts"):
        validate_wave_counts(counts)


def test_validate_rejects_unknown_status():
    with pytest.raises(ValueError, match="unknown status 'pending'"):
        validate_wave_counts({"pending": 1})


def test_validate_rejects_non_string_status():
    with pytest.raises(TypeError, match="must be a string"):
        validate_wave_counts({1: 1})


@pytest.mark.parametrize("value", [True, 1.0, "3", None])
def test_validate_rejects_non_integer_counts(value):
    with pytest.raises(TypeError, match=r"counts\['active'\]"):
        validate_wave_counts({"active": value})


def test_validate_rejects_negative_counts():
    with pytest.raises(ValueError, match=r"counts\['grading'\]: must be >= 0"):
        validate_wave_counts({"grading": -1})


def test_tally_counts_statuses():
    statuses = ["active", "accepted", "rejected", "accepted", "grading"]
    assert tally_wave_statuses(statuses) == {
        "active": 1,
        "grading": 1,
        "accepted": 2,
        "rejected": 1,
    }


def test_tally_empty_iterable_is_all_zero():
    assert tally_wave_statuses(iter(())) == dict.fromkeys(STATUSES, 0)


@pytest.mark.parametrize("statuses", ["active", b"active", {"active": 1}, 5, None])
def test_tally_rejects_non_iterables_and_strings(statuses):
    with pytest.raises(TypeError, match="statuses"):
        tally_wave_statuses(statuses)


def test_tally_reports_index_of_bad_status():
    with pytest.raises(ValueError, match=r"statuses\[1\]: unknown status 'done'"):
        tally_wave_statuses(["active", "done"])
    with pytest.raises(TypeError, match=r"statuses\[0\]"):
        tally_wave_statuses([None])


def test_render_full_card():
    card = render_wave_status_card(
        "wave-7", {"active": 3, "grading": 2, "accepted": 5, "rejected": 1}
    )
    assert card == (
        "Yubot wave status: wave-7 (public repo)\n"
        "Graded tasks\n"
        "  Active     3\n"
        "  Grading    2\n"
        "  Accepted   5\n"
        "  Rejected   1\n"
        "  Total     11\n"
        "Acceptance rate: 83.3% (5 of 6 decided)\n"
        "The Ormas team"
    )


def test_render_private_repo_and_empty_wave():
    card = render_wave_status_card(" wave-1 ", {}, repo="private")
    assert card == (
        "Yubot wave status: wave-1 (private repo)\n"
        "Graded tasks\n"
        "  Active    0\n"
        "  Grading   0\n"
        "  Accepted  0\n"
        "  Rejected  0\n"
        "  Total     0\n"
        "Acceptance rate: n/a (0 decided)\n"
        "The Ormas team"
    )


def test_render_counts_are_right_aligned_to_total_width():
    card = render_wave_status_card("w", {"active": 1000, "accepted": 7})
    lines = card.splitlines()
    assert lines[2] == "  Active    1000"
    assert lines[4] == "  Accepted     7"
    assert lines[6] == "  Total     1007"
    assert len({len(line) for line in lines[2:7]}) == 1


@pytest.mark.parametrize(
    ("accepted", "rejected", "expected"),
    [
        (1, 0, "100.0% (1 of 1 decided)"),
        (0, 4, "0.0% (0 of 4 decided)"),
        (2, 1, "66.7% (2 of 3 decided)"),
        (1, 2, "33.3% (1 of 3 decided)"),
        (1, 7, "12.5% (1 of 8 decided)"),
        (1, 1999, "0.1% (1 of 2000 decided)"),
        (1, 2000, "0.0% (1 of 2001 decided)"),
    ],
)
def test_render_acceptance_rate_rounds_half_up(accepted, rejected, expected):
    card = render_wave_status_card(
        "w", {"accepted": accepted, "rejected": rejected, "active": 9}
    )
    assert card.splitlines()[-2] == f"Acceptance rate: {expected}"


def test_render_ignores_active_and_grading_in_rate():
    card = render_wave_status_card("w", {"active": 50, "grading": 50, "accepted": 1})
    assert "Acceptance rate: 100.0% (1 of 1 decided)" in card


def test_render_is_deterministic():
    counts = {"rejected": 1, "accepted": 2, "grading": 3, "active": 4}
    reordered = dict(reversed(list(counts.items())))
    assert render_wave_status_card("w", counts) == render_wave_status_card(
        "w", reordered
    )


def test_render_accepts_tally_output():
    counts = tally_wave_statuses(["accepted", "rejected", "active"])
    card = render_wave_status_card("w", counts)
    assert "Acceptance rate: 50.0% (1 of 2 decided)" in card


@pytest.mark.parametrize("wave", [None, 7, b"wave"])
def test_render_rejects_non_string_wave(wave):
    with pytest.raises(TypeError, match="wave"):
        render_wave_status_card(wave, {})


@pytest.mark.parametrize("wave", ["", "   ", "\t"])
def test_render_rejects_empty_wave(wave):
    with pytest.raises(ValueError, match="non-empty"):
        render_wave_status_card(wave, {})


@pytest.mark.parametrize("wave", ["wave\n2", "wave\r2"])
def test_render_rejects_multiline_wave(wave):
    with pytest.raises(ValueError, match="single line"):
        render_wave_status_card(wave, {})


@pytest.mark.parametrize("repo", ["Public", "internal", "", None])
def test_render_rejects_unknown_repo(repo):
    with pytest.raises(ValueError, match="repo: must be one of public, private"):
        render_wave_status_card("w", {}, repo=repo)


def test_render_validates_counts():
    with pytest.raises(ValueError, match="unknown status"):
        render_wave_status_card("w", {"cancelled": 1})
    with pytest.raises(ValueError, match="must be >= 0"):
        render_wave_status_card("w", {"accepted": -2})
