"""Deterministic tests for the Yubot quote confirmation card builder."""

import dataclasses
import re
from decimal import Decimal

import pytest

from subnet_contracts.yubot_quote_confirmation_card import (
    REPO_VISIBILITIES,
    SIGNATURE,
    QuoteConfirmationCard,
    build_quote_confirmation_card,
    is_confirmed,
)


def make_kwargs(**overrides):
    kwargs = {
        "job_id": "job_abc123",
        "repo_visibility": "public repo",
        "scope_summary": "Add a retry helper to the envelope module.",
        "allowed_paths": ["src/pkg/retry.py", "tests/test_retry.py"],
        "verification_command": "pytest -q tests/test_retry.py",
        "max_spend": "12.50",
    }
    kwargs.update(overrides)
    return kwargs


def make_card(**overrides):
    return build_quote_confirmation_card(**make_kwargs(**overrides))


def test_builds_card_with_normalized_fields():
    card = make_card(
        scope_summary="  Add a retry helper.  ",
        verification_command="\tpytest -q\t",
        allowed_paths=("b.py", "a.py"),
    )
    assert card.job_id == "job_abc123"
    assert card.repo_visibility == "public repo"
    assert card.scope_summary == "Add a retry helper."
    assert card.verification_command == "pytest -q"
    assert card.allowed_paths == ("b.py", "a.py")
    assert card.max_spend == Decimal("12.50")
    assert card.currency == "USD"
    assert card.graded is False


def test_card_is_immutable():
    card = make_card()
    with pytest.raises(dataclasses.FrozenInstanceError):
        card.max_spend = Decimal("999")


def test_input_list_is_not_mutated_or_aliased():
    paths = ["a.py", "b.py"]
    card = make_card(allowed_paths=paths)
    paths.append("c.py")
    assert card.allowed_paths == ("a.py", "b.py")


def test_render_text_exact_output_for_graded_private_repo():
    card = make_card(repo_visibility="private repo", graded=True, max_spend=40)
    assert card.render_text() == (
        "Yubot quote confirmation: Graded job job_abc123\n"
        "Repository: private repo\n"
        "\n"
        "Task scope:\n"
        "  Add a retry helper to the envelope module.\n"
        "Files that may change:\n"
        "  - src/pkg/retry.py\n"
        "  - tests/test_retry.py\n"
        "\n"
        "Verification command:\n"
        "  pytest -q tests/test_retry.py\n"
        "\n"
        "Maximum authorized spend: 40.00 USD\n"
        "\n"
        "No work starts and nothing is charged until you confirm.\n"
        "To approve, reply exactly: CONFIRM job_abc123\n"
        "\n"
        "-- The Ormas team\n"
    )


def test_render_text_ungraded_public_repo_header():
    text = make_card().render_text()
    assert text.startswith("Yubot quote confirmation: Job job_abc123\n")
    assert "Repository: public repo\n" in text
    assert "Graded" not in text


def test_render_is_deterministic():
    assert make_card().render_text() == make_card().render_text()
    assert make_card().to_dict() == make_card().to_dict()


def test_to_dict_contents():
    card = make_card(max_spend=Decimal("7.5"), currency="EUR", graded=True)
    assert card.to_dict() == {
        "job_id": "job_abc123",
        "repo_visibility": "public repo",
        "graded": True,
        "scope_summary": "Add a retry helper to the envelope module.",
        "allowed_paths": ["src/pkg/retry.py", "tests/test_retry.py"],
        "verification_command": "pytest -q tests/test_retry.py",
        "max_spend": "7.50",
        "currency": "EUR",
        "confirmation_phrase": "CONFIRM job_abc123",
        "signature": "The Ormas team",
    }


def test_signature_and_visibilities_constants():
    assert SIGNATURE == "The Ormas team"
    assert REPO_VISIBILITIES == ("public repo", "private repo")


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("12.5", "12.50"),
        (" 3 ", "3.00"),
        (1, "1.00"),
        (Decimal("0.01"), "0.01"),
        (Decimal("5.000"), "5.00"),
        ("1E+2", "100.00"),
    ],
)
def test_valid_spend_amounts(raw, expected):
    card = make_card(max_spend=raw)
    assert card.max_spend_display == f"{expected} USD"
    assert card.to_dict()["max_spend"] == expected


@pytest.mark.parametrize("raw", [12.5, True, None, [1]])
def test_spend_wrong_type(raw):
    with pytest.raises(TypeError, match="max_spend"):
        make_card(max_spend=raw)


@pytest.mark.parametrize(
    "raw",
    ["abc", "", "NaN", "Infinity", Decimal("-Infinity"), "0", 0, "-1", "0.001", "1.005", "1e40"],
)
def test_spend_invalid_value(raw):
    with pytest.raises(ValueError, match="max_spend"):
        make_card(max_spend=raw)


@pytest.mark.parametrize("job_id", ["", "job 1", "job/1", "job\n1"])
def test_job_id_invalid_value(job_id):
    with pytest.raises(ValueError, match="job_id"):
        make_card(job_id=job_id)


def test_job_id_wrong_type():
    with pytest.raises(TypeError, match="job_id"):
        make_card(job_id=123)


@pytest.mark.parametrize("visibility", ["public", "Public repo", "internal repo", ""])
def test_repo_visibility_invalid_value(visibility):
    with pytest.raises(ValueError, match="repo_visibility"):
        make_card(repo_visibility=visibility)


def test_repo_visibility_wrong_type():
    with pytest.raises(TypeError, match="repo_visibility"):
        make_card(repo_visibility=None)


@pytest.mark.parametrize("field", ["scope_summary", "verification_command"])
@pytest.mark.parametrize("value", ["", "   ", "line one\nline two", "a\rb"])
def test_text_fields_invalid_value(field, value):
    with pytest.raises(ValueError, match=field):
        make_card(**{field: value})


@pytest.mark.parametrize("field", ["scope_summary", "verification_command"])
def test_text_fields_wrong_type(field):
    with pytest.raises(TypeError, match=field):
        make_card(**{field: b"pytest"})


@pytest.mark.parametrize("paths", ["src/a.py", b"src/a.py", None, {"a.py"}])
def test_allowed_paths_wrong_container(paths):
    with pytest.raises(TypeError, match="allowed_paths"):
        make_card(allowed_paths=paths)


@pytest.mark.parametrize(
    ("paths", "message"),
    [
        ([], "must not be empty"),
        (["a.py", ""], r"allowed_paths\[1\]: must not be empty"),
        (["/etc/passwd"], "relative path"),
        (["src/../../x.py"], "relative path"),
        (["a.py", " a.py "], "duplicate"),
        (["a\nb.py"], "single line"),
    ],
)
def test_allowed_paths_invalid_value(paths, message):
    with pytest.raises(ValueError, match=message):
        make_card(allowed_paths=paths)


def test_allowed_paths_item_wrong_type():
    with pytest.raises(TypeError, match=r"allowed_paths\[0\]"):
        make_card(allowed_paths=[1])


@pytest.mark.parametrize("currency", ["usd", "US", "USDT", ""])
def test_currency_invalid_value(currency):
    with pytest.raises(ValueError, match="currency"):
        make_card(currency=currency)


def test_currency_wrong_type():
    with pytest.raises(TypeError, match="currency"):
        make_card(currency=None)


@pytest.mark.parametrize("graded", [1, "yes", None])
def test_graded_wrong_type(graded):
    with pytest.raises(TypeError, match="graded"):
        make_card(graded=graded)


def test_builder_requires_keyword_arguments():
    with pytest.raises(TypeError):
        build_quote_confirmation_card("job_abc123")  # type: ignore[misc]


@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        ("CONFIRM job_abc123", True),
        ("  CONFIRM job_abc123\n", True),
        ("confirm job_abc123", False),
        ("CONFIRM  job_abc123", False),
        ("CONFIRM job_abc12", False),
        ("CONFIRM", False),
        ("yes", False),
        ("", False),
    ],
)
def test_is_confirmed(reply, expected):
    assert is_confirmed(make_card(), reply) is expected


def test_is_confirmed_wrong_types():
    with pytest.raises(TypeError, match="card"):
        is_confirmed(make_card().to_dict(), "CONFIRM job_abc123")
    with pytest.raises(TypeError, match="reply"):
        is_confirmed(make_card(), None)


def test_card_output_uses_only_allowed_terminology():
    card = make_card(repo_visibility="private repo", graded=True)
    text = card.render_text() + repr(card.to_dict())
    assert isinstance(card, QuoteConfirmationCard)
    assert "private repo" in text
    assert "Graded" in text
    assert not re.search(r"\b(reserve|margin)\b", text, re.IGNORECASE)
