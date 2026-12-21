"""Deterministic tests for the offline partner connector smoke harness."""

from __future__ import annotations

import json
import re
from decimal import Decimal

import pytest

from subnet_contracts.partner_connector_smoke_runner import (
    MOCK_PARTNER_FIXTURES,
    SCHEMA_VERSION,
    TERMINOLOGY,
    Ceiling,
    Disposition,
    Quote,
    SmokeReport,
    evaluate_quote,
    parse_quote,
    run_partner_connector_smoke,
    serialize_disposition,
    serialize_report,
)

PUBLIC_SOURCE = "public repo"
PRIVATE_SOURCE = "private repo"
GRADED_SOURCE = "Graded"


def _raw_quote(**overrides):
    raw = {
        "quote_id": "Q-1001",
        "partner": "Partner A",
        "amount": "100.00",
    }
    raw.update(overrides)
    return raw


def _quote(**overrides):
    fields = {
        "quote_id": "Q-1001",
        "partner": "Partner A",
        "amount": Decimal("100.00"),
    }
    fields.update(overrides)
    return Quote(**fields)


def _disposition(**overrides):
    fields = {
        "case_id": "public-repo-parse-ok",
        "quote_id": "Q-1001",
        "disposition": "accept",
        "reason": None,
        "amount": "100.00",
        "ceiling": "200.00",
        "source": PUBLIC_SOURCE,
    }
    fields.update(overrides)
    return Disposition(**fields)


# --- quote parsing ------------------------------------------------------


def test_parse_quote_string_amount_with_currency_and_commas():
    quote = parse_quote(_raw_quote(amount="$1,250.50"))
    assert quote == Quote(
        quote_id="Q-1001",
        partner="Partner A",
        amount=Decimal("1250.50"),
        currency="USD",
    )


def test_parse_quote_accepts_int_and_decimal():
    assert parse_quote(_raw_quote(amount=7)).amount == Decimal("7.00")
    assert parse_quote(_raw_quote(amount=Decimal("10.005"))).amount == Decimal("10.01")


def test_parse_quote_rounds_half_up_to_cents():
    assert parse_quote(_raw_quote(amount="5.005")).amount == Decimal("5.01")
    assert parse_quote(_raw_quote(amount="5.004")).amount == Decimal("5.00")
    assert parse_quote(_raw_quote(amount="0.005")).amount == Decimal("0.01")


def test_parse_quote_normalizes_text_fields_and_currency():
    quote = parse_quote(
        _raw_quote(quote_id="  Q-1  ", partner="  Partner   A ", currency=" usd ")
    )
    assert quote.quote_id == "Q-1"
    assert quote.partner == "Partner A"
    assert quote.currency == "USD"


def test_parse_quote_defaults_currency_to_usd():
    assert parse_quote(_raw_quote()).currency == "USD"


def test_parse_quote_zero_is_allowed():
    assert parse_quote(_raw_quote(amount="0")).amount == Decimal("0.00")


@pytest.mark.parametrize("amount", [12.5, 0.0, float("nan")])
def test_parse_quote_rejects_floats(amount):
    with pytest.raises(TypeError):
        parse_quote(_raw_quote(amount=amount))


def test_parse_quote_rejects_bool_as_amount():
    with pytest.raises(TypeError):
        parse_quote(_raw_quote(amount=True))


def test_parse_quote_rejects_non_finite_amounts():
    with pytest.raises(ValueError):
        parse_quote(_raw_quote(amount="NaN"))
    with pytest.raises(ValueError):
        parse_quote(_raw_quote(amount="Infinity"))


def test_parse_quote_rejects_accounting_negative():
    with pytest.raises(ValueError):
        parse_quote(_raw_quote(amount="(25.00)"))


def test_parse_quote_rejects_garbage_amount_strings():
    for bad in ["abc", "", "  ", "--5", "12..3"]:
        with pytest.raises(ValueError):
            parse_quote(_raw_quote(amount=bad))


def test_parse_quote_requires_mapping():
    with pytest.raises(TypeError):
        parse_quote(["not", "a", "mapping"])  # type: ignore[arg-type]


@pytest.mark.parametrize("missing", ["quote_id", "partner", "amount"])
def test_parse_quote_missing_required_key(missing):
    raw = _raw_quote()
    del raw[missing]
    with pytest.raises(ValueError):
        parse_quote(raw)


@pytest.mark.parametrize("field", ["quote_id", "partner"])
def test_parse_quote_blank_text_fields_rejected(field):
    with pytest.raises(ValueError):
        parse_quote(_raw_quote(**{field: "   "}))
    with pytest.raises(TypeError):
        parse_quote(_raw_quote(**{field: 42}))


def test_parse_quote_invalid_currency_rejected():
    with pytest.raises(ValueError):
        parse_quote(_raw_quote(currency="US"))
    with pytest.raises(ValueError):
        parse_quote(_raw_quote(currency="US1"))
    with pytest.raises(TypeError):
        parse_quote(_raw_quote(currency=840))


# --- ceiling refusal ----------------------------------------------------


def test_evaluate_quote_accepts_below_ceiling():
    outcome = evaluate_quote(_quote(amount=Decimal("99.99")), Ceiling("Partner A", Decimal("100.00")))
    assert outcome.disposition == "accept"
    assert outcome.reason is None
    assert outcome.amount == "99.99"
    assert outcome.ceiling == "100.00"


def test_evaluate_quote_accepts_quote_equal_to_ceiling():
    outcome = evaluate_quote(_quote(), Ceiling("Partner A", Decimal("100.00")))
    assert outcome.disposition == "accept"
    assert outcome.reason is None


def test_evaluate_quote_refuses_quote_above_ceiling():
    outcome = evaluate_quote(_quote(amount=Decimal("100.01")), Ceiling("Partner A", Decimal("100.00")))
    assert outcome.disposition == "refuse"
    assert outcome.reason == "exceeds_ceiling"


def test_evaluate_quote_refuses_partner_mismatch():
    outcome = evaluate_quote(_quote(), Ceiling("Partner B", Decimal("100.00")))
    assert outcome.disposition == "refuse"
    assert outcome.reason == "partner_mismatch"


def test_evaluate_quote_refuses_currency_mismatch():
    outcome = evaluate_quote(
        _quote(currency="EUR"), Ceiling("Partner A", Decimal("100.00"), currency="USD")
    )
    assert outcome.disposition == "refuse"
    assert outcome.reason == "currency_mismatch"


def test_evaluate_quote_requires_typed_arguments():
    with pytest.raises(TypeError):
        evaluate_quote(_raw_quote(), Ceiling("Partner A", Decimal("1")))  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        evaluate_quote(_quote(), Decimal("1"))  # type: ignore[arg-type]


def test_evaluate_quote_rejects_negative_or_non_decimal_ceiling():
    with pytest.raises(ValueError):
        evaluate_quote(_quote(), Ceiling("Partner A", Decimal("-1")))
    with pytest.raises(TypeError):
        evaluate_quote(_quote(), Ceiling("Partner A", 100))  # type: ignore[arg-type]


# --- disposition serialization -----------------------------------------


def test_serialize_disposition_is_sorted_json_with_trailing_newline():
    text = serialize_disposition(_disposition())
    assert text.endswith("\n")
    payload = json.loads(text)
    assert list(payload) == sorted(payload)
    assert payload == {
        "amount": "100.00",
        "case_id": "public-repo-parse-ok",
        "ceiling": "200.00",
        "disposition": "accept",
        "quote_id": "Q-1001",
        "reason": None,
        "schema_version": SCHEMA_VERSION,
        "source": PUBLIC_SOURCE,
    }


def test_serialize_disposition_is_deterministic_and_round_trips():
    first = serialize_disposition(_disposition())
    second = serialize_disposition(_disposition())
    assert first == second
    assert json.loads(first)["disposition"] == "accept"


def test_serialize_disposition_keeps_refusal_reason():
    payload = json.loads(
        serialize_disposition(
            _disposition(disposition="refuse", reason="exceeds_ceiling", source=GRADED_SOURCE)
        )
    )
    assert payload["disposition"] == "refuse"
    assert payload["reason"] == "exceeds_ceiling"
    assert payload["source"] == GRADED_SOURCE


def test_serialize_disposition_rejects_other_types():
    with pytest.raises(TypeError):
        serialize_disposition({"case_id": "not-a-disposition"})  # type: ignore[arg-type]


# --- smoke run ----------------------------------------------------------


def test_smoke_run_over_mock_fixtures_passes_every_case():
    report = run_partner_connector_smoke()
    assert isinstance(report, SmokeReport)
    assert report.schema_version == SCHEMA_VERSION
    assert report.terminology == TERMINOLOGY
    assert report.fixture_count == len(MOCK_PARTNER_FIXTURES)
    assert report.fail_count == 0
    assert report.pass_count == report.fixture_count


def test_smoke_run_is_deterministic():
    first = run_partner_connector_smoke()
    second = run_partner_connector_smoke()
    assert first == second
    assert serialize_report(first) == serialize_report(second)


def test_smoke_report_covers_accept_refuse_and_error():
    report = run_partner_connector_smoke()
    outcomes = {disposition.disposition for disposition in report.dispositions}
    assert outcomes == {"accept", "refuse", "error"}


def test_smoke_fixtures_use_only_allowed_terminology():
    for fixture in MOCK_PARTNER_FIXTURES:
        assert fixture["source"] in TERMINOLOGY, fixture["case_id"]
    assert TERMINOLOGY == ("public repo", "private repo", "Graded")


def test_smoke_report_terminology_matches_report_field():
    report = json.loads(serialize_report(run_partner_connector_smoke()))
    assert report["terminology"] == list(TERMINOLOGY)
    assert report["schema_version"] == SCHEMA_VERSION
    for disposition in report["dispositions"]:
        assert disposition["source"] in TERMINOLOGY


def test_smoke_run_records_mismatched_expectation_as_failure():
    fixtures = [
        {
            "case_id": "public-repo-expect-mismatch",
            "source": PUBLIC_SOURCE,
            "expect": "accept",
            "quote": {"quote_id": "Q-9", "partner": "Partner A", "amount": "500.00"},
            "ceiling": {"partner": "Partner A", "limit": "100.00"},
        }
    ]
    report = run_partner_connector_smoke(fixtures)
    assert report.pass_count == 0
    assert report.fail_count == 1
    assert report.dispositions[0].disposition == "refuse"


def test_smoke_run_marks_case_without_expectation_as_failure():
    fixtures = [
        {
            "case_id": "Graded-no-expectation",
            "source": GRADED_SOURCE,
            "quote": {"quote_id": "Q-10", "partner": "Partner A", "amount": "10.00"},
            "ceiling": {"partner": "Partner A", "limit": "100.00"},
        }
    ]
    report = run_partner_connector_smoke(fixtures)
    assert report.fail_count == 1
    assert report.dispositions[0].disposition == "accept"


def test_smoke_run_handles_empty_fixture_sequence():
    report = run_partner_connector_smoke([])
    assert report == SmokeReport(
        schema_version=SCHEMA_VERSION,
        terminology=TERMINOLOGY,
        fixture_count=0,
        pass_count=0,
        fail_count=0,
        dispositions=(),
    )
    payload = json.loads(serialize_report(report))
    assert payload["dispositions"] == []
    assert payload["fixture_count"] == 0


def test_smoke_run_never_raises_for_malformed_fixture():
    fixtures = [
        {
            "case_id": "private-repo-malformed-quote",
            "source": PRIVATE_SOURCE,
            "expect": "error",
            "quote": {"quote_id": "Q-11", "partner": "Partner A", "amount": 1.25},
            "ceiling": {"partner": "Partner A", "limit": "100.00"},
        },
        {
            "case_id": "Graded-missing-ceiling",
            "source": GRADED_SOURCE,
            "expect": "error",
            "quote": {"quote_id": "Q-12", "partner": "Partner A", "amount": "10.00"},
        },
    ]
    report = run_partner_connector_smoke(fixtures)
    assert [d.disposition for d in report.dispositions] == ["error", "error"]
    assert report.fail_count == 0
    assert all(d.reason for d in report.dispositions)


def test_smoke_run_preserves_fixture_order():
    report = run_partner_connector_smoke()
    assert [d.case_id for d in report.dispositions] == [f["case_id"] for f in MOCK_PARTNER_FIXTURES]


def test_smoke_run_rejects_non_sequence_fixtures():
    with pytest.raises(TypeError):
        run_partner_connector_smoke("not-a-sequence")  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        run_partner_connector_smoke(42)  # type: ignore[arg-type]


def test_serialize_report_rejects_other_types():
    with pytest.raises(TypeError):
        serialize_report({"schema_version": 1})  # type: ignore[arg-type]


# --- terminology and privacy guard --------------------------------------


def _sample_output() -> str:
    report = run_partner_connector_smoke()
    parts = [serialize_report(report)]
    parts.extend(serialize_disposition(disposition) for disposition in report.dispositions)
    return "".join(parts)


def test_outputs_use_only_allowed_terminology_as_source_labels():
    report_text = serialize_report(run_partner_connector_smoke())
    for source in TERMINOLOGY:
        assert json.dumps(source) in report_text
    for disposition in run_partner_connector_smoke().dispositions:
        assert disposition.source in TERMINOLOGY


def test_outputs_contain_no_personal_or_provider_identifiers():
    text = _sample_output()
    assert "public repo" in text
    assert "private repo" in text
    assert "Graded" in text
    assert "@" not in text and "\\" not in text
    assert "http://" not in text and "https://" not in text


def test_fixture_partner_labels_are_neutral_placeholders():
    partners = set()
    for fixture in MOCK_PARTNER_FIXTURES:
        partners.add(fixture["quote"]["partner"])
        partners.add(fixture["ceiling"]["partner"])
    for partner in partners:
        assert re.fullmatch(r"Partner [A-Z]", partner), partner


def test_disposition_payload_carries_only_expected_keys():
    payload = json.loads(serialize_disposition(_disposition()))
    assert set(payload) == {
        "amount",
        "case_id",
        "ceiling",
        "disposition",
        "quote_id",
        "reason",
        "schema_version",
        "source",
    }
