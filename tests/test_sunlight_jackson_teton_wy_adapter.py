import dataclasses
import json

import pytest

from subnet_contracts.sunlight.jackson_teton_wy_adapter import (
    AgendaDiff,
    normalize_jackson_teton_docket,
)

TOWN_URL = "https://www.jacksonwy.gov/AgendaCenter/ViewFile/Agenda/_03022026-100"
COUNTY_URL = "https://www.tetoncountywy.gov/AgendaCenter/ViewFile/Agenda/_03022026-200"


def docket(items, **overrides):
    values = {
        "jurisdiction": "Town of Jackson",
        "document_type": "agenda",
        "meeting_date": "2026-03-02",
        "source_url": TOWN_URL,
        "items": items,
    }
    values.update(overrides)
    return values


def item(record_id="1", title="Consent agenda", **extra):
    return {"id": record_id, "title": title, **extra}


def test_town_agenda_items_are_added_in_docket_order():
    records = normalize_jackson_teton_docket(docket([
        item("2", "Approval of  minutes\n"),
        item(3, "Budget amendment", amount="12,500.00"),
    ]))
    assert [r.record_id for r in records] == ["2", "3"]
    first, second = records
    assert first == AgendaDiff(
        jurisdiction="town_of_jackson_wy",
        body="Town of Jackson Town Council",
        document_type="agenda",
        meeting_date="2026-03-02",
        record_id="2",
        change="added",
        title="Approval of minutes",
        amount_cents=None,
        changed_fields=(),
        source_url=TOWN_URL,
    )
    assert second.amount_cents == 1_250_000


def test_records_are_frozen_and_json_serializable():
    (record,) = normalize_jackson_teton_docket(docket([item()]))
    with pytest.raises(dataclasses.FrozenInstanceError):
        record.title = "Other"
    data = dataclasses.asdict(record)
    assert json.loads(json.dumps(data)) == {**data, "changed_fields": []}


@pytest.mark.parametrize(
    ("alias", "expected", "body"),
    [
        ("Town of Jackson", "town_of_jackson_wy", "Town of Jackson Town Council"),
        ("town_of_jackson", "town_of_jackson_wy", "Town of Jackson Town Council"),
        ("Teton County, WY", "teton_county_wy", "Teton County Board of County Commissioners"),
        ("JIM", "jackson_teton_jim_wy", "Joint Information Meeting"),
        ("Joint Information Meeting", "jackson_teton_jim_wy", "Joint Information Meeting"),
    ],
)
def test_jurisdiction_aliases(alias, expected, body):
    payload = docket([item()], jurisdiction=alias)
    del payload["source_url"]
    (record,) = normalize_jackson_teton_docket(payload)
    assert record.jurisdiction == expected
    assert record.body == body
    assert record.source_url.startswith("https://www.")
    assert record.source_url.endswith("/AgendaCenter")


def test_county_voucher_amounts_and_item_urls():
    voucher_url = "https://www.tetoncountywy.gov/DocumentCenter/View/555"
    records = normalize_jackson_teton_docket(docket(
        [
            item("V-1", "Road maintenance supplies", amount="$1,034.5"),
            item("V-2", "Utility refund credit", amount="-20", source_url=voucher_url),
            item("V-3", "Software license", amount=300),
        ],
        jurisdiction="Teton County",
        document_type="Voucher",
        source_url=COUNTY_URL,
    ))
    assert [r.amount_cents for r in records] == [103_450, -2_000, 30_000]
    assert [r.source_url for r in records] == [COUNTY_URL, voucher_url, COUNTY_URL]
    assert {r.document_type for r in records} == {"voucher"}


def test_jim_accepts_either_official_domain():
    records = normalize_jackson_teton_docket(docket(
        [item("1", source_url=TOWN_URL), item("2", source_url=COUNTY_URL)],
        jurisdiction="JIM",
        source_url=COUNTY_URL,
    ))
    assert [r.source_url for r in records] == [TOWN_URL, COUNTY_URL]


def test_personal_name_fields_are_dropped():
    (record,) = normalize_jackson_teton_docket(docket(
        [item("V-1", "Office supplies", amount="10.00", payee="Payee Name",
              presenter="Presenter Name", submitted_by="Staff Name")],
        document_type="voucher",
    ))
    assert "Name" not in json.dumps(dataclasses.asdict(record))


def test_diff_against_previous_docket():
    previous = docket([
        item("1", "Consent agenda"),
        item("2", "Lodging tax report", amount="100.00"),
        item("3", "Withdrawn item"),
        item("4", "Unchanged item"),
    ])
    current = docket([
        item("5", "New public hearing"),
        item("4", "Unchanged item"),
        item("2", "Lodging tax report (revised)", amount="150.00"),
        item("1", "Consent agenda"),
    ])
    records = normalize_jackson_teton_docket(current, previous)
    assert [(r.record_id, r.change, r.changed_fields) for r in records] == [
        ("5", "added", ()),
        ("2", "modified", ("title", "amount_cents")),
        ("3", "removed", ()),
    ]
    assert records[1].title == "Lodging tax report (revised)"
    assert records[2].title == "Withdrawn item"


def test_source_url_change_is_reported():
    previous = docket([item("1")])
    current = docket([item("1", source_url=TOWN_URL + "?html=true")])
    (record,) = normalize_jackson_teton_docket(current, previous)
    assert record.changed_fields == ("source_url",)


def test_identical_dockets_produce_no_records_and_are_deterministic():
    payload = docket([item("1"), item("2", amount="5")])
    assert normalize_jackson_teton_docket(payload, payload) == ()
    assert normalize_jackson_teton_docket(payload) == normalize_jackson_teton_docket(payload)


def test_empty_docket():
    assert normalize_jackson_teton_docket(docket([])) == ()


@pytest.mark.parametrize(
    "overrides",
    [
        {"jurisdiction": "Town of Wilson"},
        {"jurisdiction": ""},
        {"document_type": "minutes"},
        {"meeting_date": "03/02/2026"},
        {"meeting_date": "2026-02-30"},
        {"source_url": "http://www.jacksonwy.gov/AgendaCenter"},
        {"source_url": "https://jacksonwy.gov.example.com/agenda"},
        {"source_url": "https://user@www.jacksonwy.gov/agenda"},
        {"source_url": COUNTY_URL},
    ],
)
def test_invalid_docket_fields_are_rejected(overrides):
    with pytest.raises(ValueError):
        normalize_jackson_teton_docket(docket([item()], **overrides))


@pytest.mark.parametrize(
    "items",
    [
        {"1": item()},
        ["not an object"],
        [{"title": "Missing ID"}],
        [{"id": True, "title": "Boolean ID"}],
        [item(title="  ")],
        [item("1"), item("1")],
        [item(amount=1.5)],
        [item(amount="ten dollars")],
        [item(amount="1.005")],
        [item(amount="NaN")],
        [item(amount="sNaN")],
        [item(amount="Infinity")],
        [item(source_url="https://www.tetoncountywy.gov/x")],
    ],
)
def test_invalid_items_are_rejected(items):
    with pytest.raises(ValueError):
        normalize_jackson_teton_docket(docket(items))


def test_voucher_requires_amount():
    with pytest.raises(ValueError, match="required for vouchers"):
        normalize_jackson_teton_docket(docket([item()], document_type="voucher"))


def test_non_mapping_payload_is_rejected():
    with pytest.raises(ValueError, match="payload"):
        normalize_jackson_teton_docket([item()])


@pytest.mark.parametrize(
    "overrides",
    [
        {"meeting_date": "2026-03-16"},
        {"document_type": "voucher"},
        {"jurisdiction": "JIM"},
    ],
)
def test_previous_must_describe_same_docket(overrides):
    previous = docket([item(amount="1")], **overrides)
    with pytest.raises(ValueError, match="same docket"):
        normalize_jackson_teton_docket(docket([item(amount="1")]), previous)
