import copy
from datetime import date, datetime

import pytest

from subnet_contracts.sunlight.lobbyist_disclosure_cross_reference import (
    LobbyistOverlapMatch,
    crossReferenceLobbyistDisclosures,
)


def _disclosure(**overrides):
    record = {
        "filing_id": "LD-1",
        "registrant": "Capitol Strategies",
        "client": "Acme Paving, Inc.",
        "agencies": ["Department of Transportation"],
        "period_start": "2024-01-01",
        "period_end": "2024-03-31",
    }
    record.update(overrides)
    return record


def _award(**overrides):
    record = {
        "award_id": "C-100",
        "vendor": "ACME PAVING LLC",
        "agency": "department of  transportation",
        "award_date": "2024-02-15",
    }
    record.update(overrides)
    return record


def test_name_match_happy_path():
    (match,) = crossReferenceLobbyistDisclosures([_disclosure()], [_award()])
    assert isinstance(match, LobbyistOverlapMatch)
    assert match.to_dict() == {
        "disclosure_index": 0,
        "filing_id": "LD-1",
        "registrant": "Capitol Strategies",
        "client_name": "Acme Paving, Inc.",
        "client_id": None,
        "lobbied_agencies": ["Department of Transportation"],
        "period_start": "2024-01-01",
        "period_end": "2024-03-31",
        "award_index": 0,
        "award_id": "C-100",
        "vendor_name": "ACME PAVING LLC",
        "vendor_id": None,
        "awarding_agency": "department of transportation",
        "award_date": "2024-02-15",
        "match_type": "name",
        "normalized_name": "acme paving",
        "timing": "during",
        "agency_overlap": True,
    }


def test_no_overlap_returns_empty_tuple():
    assert crossReferenceLobbyistDisclosures([_disclosure()], [_award(vendor="Beta Builders")]) == ()
    assert crossReferenceLobbyistDisclosures([], [_award()]) == ()
    assert crossReferenceLobbyistDisclosures([_disclosure()], []) == ()


def test_registry_id_match_overrides_different_names():
    (match,) = crossReferenceLobbyistDisclosures(
        [_disclosure(client="Acme Holdings", client_id="uei123")],
        [_award(vendor="Acme Paving", vendor_id="UEI123")],
    )
    assert match.match_type == "vendor_id"
    assert match.client_id == "uei123"
    assert match.vendor_id == "UEI123"


def test_differing_registry_ids_block_name_match():
    result = crossReferenceLobbyistDisclosures(
        [_disclosure(client_id="A1")], [_award(vendor_id="B2")]
    )
    assert result == ()


def test_one_sided_registry_id_falls_back_to_name():
    (match,) = crossReferenceLobbyistDisclosures([_disclosure(client_id="A1")], [_award()])
    assert match.match_type == "name"


@pytest.mark.parametrize(
    "client, vendor",
    [
        ("The Acme Co.", "Acme"),
        ("Smith & Sons L.L.C.", "smith and sons"),
        ("Ａｃｍｅ Corp", "acme"),
        ("Company", "company"),
    ],
)
def test_name_normalization(client, vendor):
    result = crossReferenceLobbyistDisclosures([_disclosure(client=client)], [_award(vendor=vendor)])
    assert len(result) == 1


@pytest.mark.parametrize(
    "award_date, expected",
    [
        ("2023-12-31", "before"),
        ("2024-01-01", "during"),
        ("2024-03-31", "during"),
        ("2024-04-01", "after"),
        (date(2024, 2, 1), "during"),
    ],
)
def test_timing_relative_to_period(award_date, expected):
    (match,) = crossReferenceLobbyistDisclosures([_disclosure()], [_award(award_date=award_date)])
    assert match.timing == expected


def test_open_ended_period_and_undated_award():
    disclosure = _disclosure(period_start=None, period_end=None)
    (dated,) = crossReferenceLobbyistDisclosures([disclosure], [_award(award_date="1999-01-01")])
    assert dated.timing == "during"
    assert dated.period_start is None and dated.period_end is None
    (undated,) = crossReferenceLobbyistDisclosures([disclosure], [_award(award_date=None)])
    assert undated.timing is None
    assert undated.award_date is None


def test_agency_overlap_states():
    disclosures = [_disclosure(agencies="Parks Department")]
    (mismatch,) = crossReferenceLobbyistDisclosures(disclosures, [_award()])
    assert mismatch.agency_overlap is False
    assert mismatch.lobbied_agencies == ("Parks Department",)

    (no_award_agency,) = crossReferenceLobbyistDisclosures([_disclosure()], [_award(agency=None)])
    assert no_award_agency.agency_overlap is None

    (no_lobbied,) = crossReferenceLobbyistDisclosures([_disclosure(agencies=[])], [_award()])
    assert no_lobbied.agency_overlap is None
    assert no_lobbied.lobbied_agencies == ()


def test_agencies_deduplicated_in_input_order():
    (match,) = crossReferenceLobbyistDisclosures(
        [_disclosure(agencies=["DOT", "Parks", " dot ", ""])], [_award(agency="Parks")]
    )
    assert match.lobbied_agencies == ("DOT", "Parks")
    assert match.agency_overlap is True


def test_aliases_are_accepted():
    disclosure = {
        "id": 7,
        "lobbyist": "Firm",
        "client_name": "Acme",
        "uei": "X9",
        "agency": "DOT",
    }
    award = {
        "contract_id": "K-1",
        "vendor_name": "Other",
        "client_id": "x9",
        "awarding_agency": "DOT",
        "date": "2024-01-01",
    }
    (match,) = crossReferenceLobbyistDisclosures([disclosure], [award])
    assert match.filing_id == "7"
    assert match.registrant == "Firm"
    assert match.award_id == "K-1"
    assert match.match_type == "vendor_id"
    assert match.agency_overlap is True
    assert match.timing == "during"


def test_ordering_is_disclosure_then_award():
    disclosures = [
        _disclosure(filing_id="LD-2", client="Beta"),
        _disclosure(filing_id="LD-1", client="Acme"),
    ]
    awards = [
        _award(award_id="C-3", vendor="Acme"),
        _award(award_id="C-2", vendor="Beta"),
        _award(award_id="C-1", vendor="Acme Inc"),
    ]
    result = crossReferenceLobbyistDisclosures(disclosures, awards)
    assert [(m.filing_id, m.award_id) for m in result] == [
        ("LD-2", "C-2"),
        ("LD-1", "C-3"),
        ("LD-1", "C-1"),
    ]
    assert result == crossReferenceLobbyistDisclosures(disclosures, awards)


def test_accepts_generators_and_does_not_mutate_inputs():
    disclosures = [_disclosure()]
    awards = [_award()]
    before = copy.deepcopy((disclosures, awards))
    result = crossReferenceLobbyistDisclosures((d for d in disclosures), iter(awards))
    assert len(result) == 1
    assert (disclosures, awards) == before


def test_match_is_frozen():
    (match,) = crossReferenceLobbyistDisclosures([_disclosure()], [_award()])
    with pytest.raises(AttributeError):
        match.timing = "after"


@pytest.mark.parametrize("bad", [None, "text", {"client": "Acme"}, 5])
def test_non_iterable_inputs_rejected(bad):
    with pytest.raises(TypeError):
        crossReferenceLobbyistDisclosures(bad, [])
    with pytest.raises(TypeError):
        crossReferenceLobbyistDisclosures([], bad)


@pytest.mark.parametrize(
    "disclosure, error",
    [
        ("not a mapping", TypeError),
        ({1: "x", "client": "Acme"}, TypeError),
        ({"filing_id": "LD-1"}, ValueError),
        ({"client": "   "}, ValueError),
        ({"client": "!!!"}, ValueError),
        ({"client": 42}, TypeError),
        ({"client": "Acme", "filing_id": True}, TypeError),
        ({"client": "Acme", "filing_id": "a\nb"}, ValueError),
        ({"client": "Acme", "registrant": 3}, TypeError),
        ({"client": "Acme", "agencies": 3}, TypeError),
        ({"client": "Acme", "agencies": [3]}, TypeError),
        ({"client": "Acme", "period_start": "2024-13-01"}, ValueError),
        ({"client": "Acme", "period_start": datetime(2024, 1, 1)}, TypeError),
        ({"client": "Acme", "period_end": 20240101}, TypeError),
        ({"client": "Acme", "period_start": "2024-02-01", "period_end": "2024-01-01"}, ValueError),
    ],
)
def test_invalid_disclosures_rejected(disclosure, error):
    with pytest.raises(error):
        crossReferenceLobbyistDisclosures([disclosure], [])


@pytest.mark.parametrize(
    "award, error",
    [
        ({"award_id": "C-1"}, ValueError),
        ({"vendor": "Acme", "agency": 9}, TypeError),
        ({"vendor": "Acme", "award_date": "02/15/2024"}, ValueError),
        ({"vendor": "Acme", "vendor_id": ""}, ValueError),
    ],
)
def test_invalid_awards_rejected(award, error):
    with pytest.raises(error):
        crossReferenceLobbyistDisclosures([], [award])


def test_duplicate_identifiers_rejected():
    with pytest.raises(ValueError, match="duplicate"):
        crossReferenceLobbyistDisclosures([_disclosure(), _disclosure()], [])
    with pytest.raises(ValueError, match="duplicate"):
        crossReferenceLobbyistDisclosures([], [_award(), _award()])


def test_same_identifier_across_inputs_is_allowed():
    result = crossReferenceLobbyistDisclosures([_disclosure(filing_id="X")], [_award(award_id="X")])
    assert len(result) == 1
