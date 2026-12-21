import copy
from decimal import Decimal

import pytest

from subnet_contracts.factory_quote_breakdown_schema import (
    SIGNATURE,
    render_quote_breakdown,
    validate_quote_breakdown,
)


def _quote(**overrides):
    quote = {
        "currency": "USD",
        "repo_visibility": "public",
        "marketplace": [
            {
                "line_id": "mkt-1",
                "description": "Graded task: add parser tests",
                "provider_amount": "12.50",
                "quoted_amount": "12.50",
            },
            {
                "line_id": "mkt-2",
                "description": "Graded task: fix docs build",
                "provider_amount": 4,
                "quoted_amount": Decimal("4"),
            },
        ],
        "factory": [
            {
                "line_id": "fac-1",
                "description": "Software Factory orchestration: task planning",
                "amount": "3.00",
            },
        ],
    }
    quote.update(overrides)
    return quote


def test_valid_quote_is_normalized_into_two_layers():
    result = validate_quote_breakdown(_quote())
    assert result["currency"] == "USD"
    assert result["repo_visibility"] == "public"
    assert [line["line_id"] for line in result["marketplace"]["lines"]] == ["mkt-1", "mkt-2"]
    assert result["marketplace"]["lines"][0] == {
        "line_id": "mkt-1",
        "description": "Graded task: add parser tests",
        "amount": Decimal("12.50"),
    }
    assert result["marketplace"]["subtotal"] == Decimal("16.50")
    assert result["factory"]["lines"] == [
        {
            "line_id": "fac-1",
            "description": "Software Factory orchestration: task planning",
            "amount": Decimal("3.00"),
        }
    ]
    assert result["factory"]["subtotal"] == Decimal("3.00")
    assert result["total"] == Decimal("19.50")


@pytest.mark.parametrize("factory", [None, []])
def test_factory_layer_is_optional(factory):
    result = validate_quote_breakdown(_quote(factory=factory))
    assert result["factory"] == {"lines": [], "subtotal": Decimal(0)}
    assert result["total"] == result["marketplace"]["subtotal"]


def test_factory_key_may_be_omitted():
    quote = _quote()
    del quote["factory"]
    result = validate_quote_breakdown(quote)
    assert result["factory"]["lines"] == []
    assert result["total"] == Decimal("16.50")


def test_private_repo_is_accepted():
    assert validate_quote_breakdown(_quote(repo_visibility="private"))["repo_visibility"] == "private"


def test_input_is_not_mutated_and_output_is_deterministic():
    quote = _quote()
    snapshot = copy.deepcopy(quote)
    first = validate_quote_breakdown(quote)
    second = validate_quote_breakdown(quote)
    assert quote == snapshot
    assert first == second


def test_exact_arithmetic_without_rounding():
    quote = _quote(
        marketplace=[
            {
                "line_id": "mkt-1",
                "description": "Graded task",
                "provider_amount": "1" + "0" * 40 + ".01",
                "quoted_amount": "1" + "0" * 40 + ".01",
            }
        ],
        factory=[{"line_id": "fac-1", "description": "orchestration", "amount": "0.000001"}],
    )
    assert validate_quote_breakdown(quote)["total"] == Decimal("1" + "0" * 40 + ".010001")


def test_negative_zero_is_folded():
    quote = _quote(factory=[{"line_id": "fac-1", "description": "orchestration", "amount": "-0.00"}])
    amount = validate_quote_breakdown(quote)["factory"]["lines"][0]["amount"]
    assert str(amount) == "0.00"


def test_marketplace_markup_is_rejected():
    quote = _quote()
    quote["marketplace"][0]["quoted_amount"] = "12.51"
    with pytest.raises(ValueError, match="zero-markup"):
        validate_quote_breakdown(quote)


def test_marketplace_discount_is_also_rejected():
    quote = _quote()
    quote["marketplace"][0]["quoted_amount"] = "12.00"
    with pytest.raises(ValueError, match="zero-markup"):
        validate_quote_breakdown(quote)


def test_marketplace_equal_values_with_different_scale_are_accepted():
    quote = _quote()
    quote["marketplace"][0]["quoted_amount"] = "12.5"
    assert validate_quote_breakdown(quote)["marketplace"]["lines"][0]["amount"] == Decimal("12.5")


def test_marketplace_layer_must_not_be_empty():
    with pytest.raises(ValueError, match="at least one Graded marketplace line"):
        validate_quote_breakdown(_quote(marketplace=[]))


@pytest.mark.parametrize("key", ["currency", "repo_visibility", "marketplace"])
def test_missing_required_top_level_key(key):
    quote = _quote()
    del quote[key]
    with pytest.raises(ValueError, match=f"missing {key}"):
        validate_quote_breakdown(quote)


def test_unknown_top_level_key_is_rejected():
    with pytest.raises(ValueError, match="unknown keys"):
        validate_quote_breakdown(_quote(notes="extra"))


def test_factory_line_cannot_be_placed_in_marketplace_layer():
    quote = _quote()
    quote["marketplace"].append({"line_id": "fac-9", "description": "orchestration", "amount": "1"})
    with pytest.raises(ValueError, match=r"marketplace\[2\]: unknown keys \['amount'\]"):
        validate_quote_breakdown(quote)


def test_marketplace_line_cannot_be_placed_in_factory_layer():
    quote = _quote()
    quote["factory"].append(
        {
            "line_id": "mkt-9",
            "description": "Graded task",
            "provider_amount": "1",
            "quoted_amount": "1",
        }
    )
    with pytest.raises(ValueError, match=r"factory\[1\]: unknown keys"):
        validate_quote_breakdown(quote)


def test_missing_line_key_is_rejected():
    quote = _quote()
    del quote["factory"][0]["description"]
    with pytest.raises(ValueError, match=r"factory\[0\]: missing keys \['description'\]"):
        validate_quote_breakdown(quote)


def test_duplicate_line_id_across_layers_is_rejected():
    quote = _quote()
    quote["factory"][0]["line_id"] = "mkt-1"
    with pytest.raises(ValueError, match="duplicate 'mkt-1'"):
        validate_quote_breakdown(quote)


def test_duplicate_line_id_within_layer_is_rejected():
    quote = _quote()
    quote["marketplace"][1]["line_id"] = "mkt-1"
    with pytest.raises(ValueError, match="duplicate"):
        validate_quote_breakdown(quote)


@pytest.mark.parametrize("value", [1.5, True, None, [1]])
def test_amount_type_errors(value):
    quote = _quote(factory=[{"line_id": "fac-1", "description": "orchestration", "amount": value}])
    with pytest.raises(TypeError, match=r"factory\[0\]\.amount"):
        validate_quote_breakdown(quote)


@pytest.mark.parametrize(
    ("value", "message"),
    [
        ("abc", "not a valid decimal string"),
        ("NaN", "must be finite"),
        ("Infinity", "must be finite"),
        ("-1", "must be >= 0"),
        (Decimal("-0.01"), "must be >= 0"),
    ],
)
def test_amount_value_errors(value, message):
    quote = _quote()
    quote["marketplace"][0]["provider_amount"] = value
    with pytest.raises(ValueError, match=message):
        validate_quote_breakdown(quote)


@pytest.mark.parametrize("quote", [None, "quote", [], 3])
def test_quote_must_be_mapping(quote):
    with pytest.raises(TypeError, match="quote: must be a mapping"):
        validate_quote_breakdown(quote)


@pytest.mark.parametrize("layer", ["marketplace", "factory"])
@pytest.mark.parametrize("value", ["lines", {"line_id": "x"}, 5, b"x"])
def test_layer_must_be_sequence(layer, value):
    with pytest.raises(TypeError, match=f"{layer}: must be a sequence"):
        validate_quote_breakdown(_quote(**{layer: value}))


def test_layer_entries_must_be_mappings():
    with pytest.raises(TypeError, match=r"factory\[0\]: must be a mapping"):
        validate_quote_breakdown(_quote(factory=["fac-1"]))


@pytest.mark.parametrize("value", ["", "   "])
def test_blank_text_fields_are_rejected(value):
    quote = _quote()
    quote["marketplace"][0]["description"] = value
    with pytest.raises(ValueError, match="description: must be non-empty"):
        validate_quote_breakdown(quote)


def test_non_string_line_id_is_rejected():
    quote = _quote()
    quote["factory"][0]["line_id"] = 7
    with pytest.raises(TypeError, match="line_id: must be a string"):
        validate_quote_breakdown(quote)


@pytest.mark.parametrize("value", ["", None, 3])
def test_invalid_currency(value):
    with pytest.raises((TypeError, ValueError), match="currency"):
        validate_quote_breakdown(_quote(currency=value))


@pytest.mark.parametrize("value", ["internal", "PUBLIC", "", None, ["public"]])
def test_invalid_repo_visibility(value):
    with pytest.raises(ValueError, match="public repo"):
        validate_quote_breakdown(_quote(repo_visibility=value))


def test_render_is_deterministic_and_signed():
    text = render_quote_breakdown(_quote())
    assert text == render_quote_breakdown(_quote())
    assert text == (
        "Quote breakdown for a public repo (USD)\n"
        "\n"
        "Graded marketplace (zero markup):\n"
        "  mkt-1  Graded task: add parser tests  12.50\n"
        "  mkt-2  Graded task: fix docs build  4\n"
        "  Subtotal: 16.50\n"
        "\n"
        "Software Factory orchestration (optional):\n"
        "  fac-1  Software Factory orchestration: task planning  3.00\n"
        "  Subtotal: 3.00\n"
        "\n"
        "Total: 19.50 USD\n"
        "\n"
        f"-- {SIGNATURE}\n"
    )
    assert SIGNATURE == "The Ormas team"


def test_render_without_factory_lines():
    text = render_quote_breakdown(_quote(repo_visibility="private", factory=None))
    assert text.startswith("Quote breakdown for a private repo (USD)\n")
    assert "  (none)\n  Subtotal: 0\n" in text
    assert "Total: 16.50 USD\n" in text


def test_render_rejects_invalid_quote():
    with pytest.raises(ValueError, match="zero-markup"):
        render_quote_breakdown(
            _quote(
                marketplace=[
                    {
                        "line_id": "mkt-1",
                        "description": "Graded task",
                        "provider_amount": "1",
                        "quoted_amount": "2",
                    }
                ]
            )
        )
