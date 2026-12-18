import dataclasses
import re

import pytest

from subnet_contracts.sunlight.bluffton_sc_adapter import (
    JURISDICTION,
    AgendaDiffItem,
    normalize_bluffton_docket,
)

DOCKET_URL = "https://www.townofbluffton.sc.gov/agendas/2026-03-10/"


def docket(items=None, **overrides):
    payload = {
        "body": "Town Council",
        "meeting_date": "2026-03-10",
        "source_url": DOCKET_URL,
        "items": [
            {
                "item_number": "7.1",
                "title": "  Consideration of   Annexation Request ",
                "section": "New Business",
                "url": "attachments/7-1.pdf",
            },
            {
                "case_number": "ZONE-02-26-001",
                "title": "Zoning Map Amendment",
            },
        ] if items is None else items,
    }
    payload.update(overrides)
    return payload


def test_town_council_items_are_normalized():
    first, second = normalize_bluffton_docket(docket())
    assert isinstance(first, AgendaDiffItem)
    assert first.jurisdiction == JURISDICTION
    assert first.body == "town_council"
    assert first.meeting_date == "2026-03-10"
    assert first.item_number == "7.1"
    assert first.title == "Consideration of Annexation Request"
    assert first.section == "New Business"
    assert first.case_number == ""
    assert first.source_url == DOCKET_URL + "attachments/7-1.pdf"
    assert second.item_number == ""
    assert second.case_number == "ZONE-02-26-001"
    assert second.source_url == DOCKET_URL
    with pytest.raises(dataclasses.FrozenInstanceError):
        first.title = "changed"


@pytest.mark.parametrize("body, expected", [
    ("Town Council", "town_council"),
    ("TC", "town_council"),
    ("Planning Commission", "planning_commission"),
    ("Town of Bluffton Planning Commission", "planning_commission"),
    ("pc", "planning_commission"),
    ("Historic Preservation Commission", "historic_preservation_commission"),
    ("HPC", "historic_preservation_commission"),
])
def test_body_aliases(body, expected):
    (item, _) = normalize_bluffton_docket(docket(body=body))
    assert item.body == expected
    assert item.item_id.startswith(f"{JURISDICTION}:{expected}:2026-03-10:")


def test_item_ids_are_deterministic_and_scoped():
    first = normalize_bluffton_docket(docket())
    again = normalize_bluffton_docket(docket())
    assert [i.item_id for i in first] == [i.item_id for i in again]
    assert re.fullmatch(
        r"us-sc-bluffton:town_council:2026-03-10:[0-9a-f]{16}", first[0].item_id
    )
    assert first[0].item_id != first[1].item_id
    other_body = normalize_bluffton_docket(docket(body="HPC"))
    other_date = normalize_bluffton_docket(docket(meeting_date="2026-03-11"))
    assert first[0].item_id != other_body[0].item_id
    assert first[0].item_id != other_date[0].item_id


def test_item_id_ignores_title_and_url_edits():
    base = normalize_bluffton_docket(docket())[0]
    edited = normalize_bluffton_docket(docket(items=[
        {"item_number": "7.1", "title": "Revised Title", "url": "other.pdf"},
    ]))[0]
    assert edited.item_id == base.item_id
    assert edited.title == "Revised Title"


@pytest.mark.parametrize("value", ["2026-03-10", "03/10/2026", "2026-03-10T18:00:00"])
def test_meeting_date_formats(value):
    (item, _) = normalize_bluffton_docket(docket(meeting_date=value))
    assert item.meeting_date == "2026-03-10"


def test_agenda_items_alias_and_empty_docket():
    payload = docket()
    payload["agenda_items"] = payload.pop("items")
    assert len(normalize_bluffton_docket(payload)) == 2
    assert normalize_bluffton_docket(docket(items=[])) == []
    payload.pop("agenda_items")
    assert normalize_bluffton_docket(payload) == []


def test_numeric_item_number_and_absolute_url():
    (item,) = normalize_bluffton_docket(docket(items=[
        {"item_number": 4, "title": "Consent Agenda",
         "url": "https://www.townofbluffton.sc.gov/docs/4.pdf"},
    ]))
    assert item.item_number == "4"
    assert item.source_url == "https://www.townofbluffton.sc.gov/docs/4.pdf"


def test_unlisted_fields_are_not_copied():
    (item,) = normalize_bluffton_docket(docket(items=[
        {"item_number": "5", "title": "Certificate of Appropriateness",
         "applicant": "Example Applicant", "presenter": "Example Presenter"},
    ]))
    values = dataclasses.asdict(item)
    assert "applicant" not in values and "presenter" not in values
    assert "Example" not in repr(values)


@pytest.mark.parametrize("overrides, message", [
    ({"body": "Board of Zoning Appeals"}, "body"),
    ({"body": ""}, "body"),
    ({"meeting_date": "March 10"}, "meeting_date"),
    ({"meeting_date": None}, "meeting_date"),
    ({"source_url": "ftp://example.gov/a"}, "source_url"),
    ({"source_url": "/relative/path"}, "source_url"),
    ({"items": {"7.1": {}}}, "items"),
    ({"items": ["not an object"]}, r"items\[0\]"),
    ({"items": [{"title": "No key"}]}, "item_number or case_number"),
    ({"items": [{"item_number": "1"}]}, r"items\[0\].title"),
    ({"items": [{"item_number": "1", "title": ["x"]}]}, r"items\[0\].title"),
    ({"items": [{"item_number": "1", "title": "A", "url": "javascript:void(0)"}]},
     r"items\[0\].url"),
    ({"items": [{"item_number": "1", "title": "A"},
                {"item_number": " 1 ", "title": "B"}]}, "duplicate"),
])
def test_invalid_payloads_are_rejected(overrides, message):
    with pytest.raises(ValueError, match=message):
        normalize_bluffton_docket(docket(**overrides))


def test_non_mapping_payload_is_rejected():
    with pytest.raises(ValueError, match="payload"):
        normalize_bluffton_docket(["not", "a", "docket"])
