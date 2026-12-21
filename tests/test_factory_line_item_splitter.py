from decimal import Decimal

import pytest

from subnet_contracts.factory_line_item_splitter import (
    FACTORY_ORCHESTRATION,
    GRADED_SETTLEMENT,
    PRIVATE_REPO,
    PUBLIC_REPO,
    InvoiceLine,
    InvoiceSplit,
    render_invoice_summary,
    split_invoice_lines,
)


def _graded(item_id="g-1", repo=PUBLIC_REPO, settled="10.00", billed=None, **extra):
    item = {
        "item_id": item_id,
        "kind": GRADED_SETTLEMENT,
        "repo": repo,
        "description": "Graded task settlement",
        "settled_usd": settled,
        "billed_usd": settled if billed is None else billed,
    }
    item.update(extra)
    return item


def _factory(item_id="f-1", repo=PRIVATE_REPO, amount="5.00", **extra):
    item = {
        "item_id": item_id,
        "kind": FACTORY_ORCHESTRATION,
        "repo": repo,
        "description": "Software Factory orchestration",
        "amount_usd": amount,
    }
    item.update(extra)
    return item


def test_splits_graded_and_factory_lines():
    split = split_invoice_lines(
        [_factory("f-1", amount="5.00"), _graded("g-1", settled="12.50")],
        factory_opt_in=True,
    )
    assert isinstance(split, InvoiceSplit)
    assert [line.item_id for line in split.graded_lines] == ["g-1"]
    assert [line.item_id for line in split.factory_lines] == ["f-1"]
    assert split.graded_total_usd == Decimal("12.50")
    assert split.factory_total_usd == Decimal("5.00")
    assert split.invoice_total_usd == Decimal("17.50")
    assert split.totals_by_repo == (
        (PUBLIC_REPO, Decimal("12.50")),
        (PRIVATE_REPO, Decimal("5.00")),
    )


def test_graded_line_is_passed_through_at_zero_markup():
    split = split_invoice_lines([_graded(settled="7.25")])
    assert split.graded_lines == (
        InvoiceLine(
            item_id="g-1",
            kind=GRADED_SETTLEMENT,
            repo=PUBLIC_REPO,
            description="Graded task settlement",
            amount_usd=Decimal("7.25"),
        ),
    )


def test_graded_only_invoice_needs_no_opt_in():
    split = split_invoice_lines([_graded("g-1"), _graded("g-2", repo=PRIVATE_REPO)])
    assert split.factory_lines == ()
    assert split.factory_total_usd == Decimal("0.00")
    assert split.invoice_total_usd == Decimal("20.00")


def test_empty_invoice():
    split = split_invoice_lines([])
    assert split.graded_lines == ()
    assert split.factory_lines == ()
    assert split.invoice_total_usd == Decimal("0.00")
    assert str(split.invoice_total_usd) == "0.00"


def test_output_is_deterministic_regardless_of_input_order():
    items = [_graded("g-2"), _factory("f-2"), _graded("g-1"), _factory("f-1")]
    forward = split_invoice_lines(items, factory_opt_in=True)
    backward = split_invoice_lines(list(reversed(items)), factory_opt_in=True)
    assert forward == backward
    assert [line.item_id for line in forward.graded_lines] == ["g-1", "g-2"]
    assert [line.item_id for line in forward.factory_lines] == ["f-1", "f-2"]


def test_accepts_int_decimal_and_padded_strings():
    split = split_invoice_lines(
        [
            _graded("g-1", settled=3, billed=Decimal("3.00")),
            _factory("f-1", amount=" 1.500 "),
        ],
        factory_opt_in=True,
    )
    assert split.graded_total_usd == Decimal("3.00")
    assert split.factory_total_usd == Decimal("1.50")


def test_negative_zero_is_folded():
    split = split_invoice_lines([_graded(settled="-0.00")])
    assert str(split.graded_total_usd) == "0.00"


def test_input_is_not_mutated():
    item = _graded()
    snapshot = dict(item)
    split_invoice_lines([item])
    assert item == snapshot


def test_accepts_generator_input():
    split = split_invoice_lines(_graded(f"g-{n}") for n in range(3))
    assert len(split.graded_lines) == 3


@pytest.mark.parametrize("billed", ["10.01", "9.99", "0"])
def test_rejects_graded_markup_or_discount(billed):
    with pytest.raises(ValueError, match="zero markup"):
        split_invoice_lines([_graded(settled="10.00", billed=billed)])


def test_rejects_factory_lines_without_opt_in():
    with pytest.raises(ValueError, match="factory_opt_in"):
        split_invoice_lines([_graded(), _factory("f-9")])


def test_rejects_duplicate_item_ids():
    with pytest.raises(ValueError, match="duplicate item_id 'x'"):
        split_invoice_lines([_graded("x"), _factory("x")], factory_opt_in=True)


def test_rejects_amount_usd_on_graded_line():
    with pytest.raises(ValueError, match="settled_usd/billed_usd"):
        split_invoice_lines([_graded(amount_usd="10.00")])


def test_rejects_settlement_fields_on_factory_line():
    with pytest.raises(ValueError, match="amount_usd only"):
        split_invoice_lines([_factory(settled_usd="5.00")], factory_opt_in=True)


@pytest.mark.parametrize("field", ["item_id", "kind", "repo", "description"])
def test_rejects_missing_text_field(field):
    item = _graded()
    del item[field]
    with pytest.raises(ValueError, match=f"missing required field '{field}'"):
        split_invoice_lines([item])


@pytest.mark.parametrize("field", ["settled_usd", "billed_usd"])
def test_rejects_missing_graded_amount(field):
    item = _graded()
    del item[field]
    with pytest.raises(ValueError, match=f"missing required field '{field}'"):
        split_invoice_lines([item])


def test_rejects_missing_factory_amount():
    item = _factory()
    del item["amount_usd"]
    with pytest.raises(ValueError, match="missing required field 'amount_usd'"):
        split_invoice_lines([item], factory_opt_in=True)


def test_rejects_blank_and_non_string_text():
    with pytest.raises(ValueError, match="must not be empty"):
        split_invoice_lines([_graded(item_id="   ")])
    with pytest.raises(TypeError, match="'description' must be a string"):
        split_invoice_lines([_graded(description=42)])


def test_rejects_unknown_kind():
    with pytest.raises(ValueError, match="kind must be one of"):
        split_invoice_lines([_graded(kind="consulting")])


@pytest.mark.parametrize("repo", ["public", "Private Repo", "internal repo"])
def test_rejects_unknown_repo(repo):
    with pytest.raises(ValueError, match="repo must be"):
        split_invoice_lines([_graded(repo=repo)])


@pytest.mark.parametrize(
    "amount, message",
    [
        ("-1.00", "must be >= 0"),
        ("1.005", "whole number of cents"),
        ("NaN", "must be finite"),
        ("Infinity", "must be finite"),
        ("ten", "not a valid decimal string"),
        ("1e100", "too large"),
    ],
)
def test_rejects_invalid_amount_values(amount, message):
    with pytest.raises(ValueError, match=message):
        split_invoice_lines([_factory(amount=amount)], factory_opt_in=True)


@pytest.mark.parametrize("amount", [1.5, True, None, [1]])
def test_rejects_invalid_amount_types(amount):
    with pytest.raises(TypeError, match="must be a Decimal, int or decimal string"):
        split_invoice_lines([_factory(amount=amount)], factory_opt_in=True)


def test_rejects_non_mapping_line():
    with pytest.raises(TypeError, match=r"line\[1\]: must be a mapping"):
        split_invoice_lines([_graded(), ("g-2", "10.00")])


@pytest.mark.parametrize("items", ["g-1", b"g-1", {"item_id": "g-1"}])
def test_rejects_non_iterable_of_mappings(items):
    with pytest.raises(TypeError, match="items"):
        split_invoice_lines(items)


@pytest.mark.parametrize("flag", [1, "yes", None])
def test_rejects_non_bool_opt_in(flag):
    with pytest.raises(TypeError, match="factory_opt_in"):
        split_invoice_lines([], factory_opt_in=flag)


def test_render_summary_is_exact_and_signed():
    split = split_invoice_lines(
        [
            _graded("g-1", settled="12.50"),
            _factory("f-1", amount="5.00"),
        ],
        factory_opt_in=True,
    )
    assert render_invoice_summary(split) == (
        "Graded marketplace settlements (zero markup)\n"
        "  g-1  [public repo]  Graded task settlement  $12.50\n"
        "  Subtotal: $12.50\n"
        "\n"
        "Software Factory orchestration (optional)\n"
        "  f-1  [private repo]  Software Factory orchestration  $5.00\n"
        "  Subtotal: $5.00\n"
        "\n"
        "Total for public repo work: $12.50\n"
        "Total for private repo work: $5.00\n"
        "Invoice total: $17.50\n"
        "\n"
        "-- The Ormas team\n"
    )


def test_render_summary_marks_empty_sections():
    text = render_invoice_summary(split_invoice_lines([_graded()]))
    assert "Software Factory orchestration (optional)\n  (none)\n  Subtotal: $0.00" in text
    assert text.endswith("-- The Ormas team\n")


def test_render_summary_rejects_other_types():
    with pytest.raises(TypeError, match="InvoiceSplit"):
        render_invoice_summary({"graded_lines": ()})
