import dataclasses
import json

import pytest

from subnet_contracts.sunlight.east_hampton_suffolk_adapter import (
    AgendaDiff,
    normalize_east_hampton_docket,
    normalize_suffolk_docket,
)

EH_URL = "https://ehamptonny.gov/AgendaCenter/ViewFile/Item/"
SC_URL = "https://legis.suffolkcountyny.gov/resos2026/"


def east_hampton(*items, meeting_date="2026-03-05"):
    return {"meeting_date": meeting_date, "resolutions": list(items)}


def suffolk(*items, meeting_date="2026-03-10"):
    return {"meeting_date": meeting_date, "dockets": list(items)}


def eh_item(**overrides):
    item = {
        "resolution_number": "2026-412",
        "title": "Authorize Montauk Harbor dredging permit application",
        "status": "Adopted",
        "hamlet": "Montauk",
        "url": EH_URL + "412",
    }
    item.update(overrides)
    return item


def sc_item(**overrides):
    item = {
        "intro_number": "I.R. 1234-2026",
        "title": "Appropriate funds for coastal resiliency planning",
        "status": "Approved",
        "district": 2,
        "url": SC_URL + "i1234-26.pdf",
    }
    item.update(overrides)
    return item


def test_east_hampton_normal_record():
    (record,) = normalize_east_hampton_docket(east_hampton(eh_item()))
    assert isinstance(record, AgendaDiff)
    assert record.jurisdiction == "town-of-east-hampton-ny"
    assert record.record_id == "east-hampton:2026-0412"
    assert record.meeting_date == "2026-03-05"
    assert record.title == "Authorize Montauk Harbor dredging permit application"
    assert record.status == "adopted"
    assert record.previous_status is None
    assert record.change == "added"
    assert record.tags == ("hamlet:montauk",)
    assert record.official_url == EH_URL + "412"
    assert len(record.content_sha256) == 64
    with pytest.raises(dataclasses.FrozenInstanceError):
        record.status = "failed"


def test_east_hampton_multiple_hamlets_sorted_and_deduplicated():
    item = eh_item(hamlets=["Springs", "east hampton north", "Springs"])
    del item["hamlet"]
    (record,) = normalize_east_hampton_docket(east_hampton(item))
    assert record.tags == ("hamlet:east-hampton-north", "hamlet:springs")


def test_east_hampton_without_hamlet_is_untagged():
    item = eh_item()
    del item["hamlet"]
    (record,) = normalize_east_hampton_docket(east_hampton(item))
    assert record.tags == ()


def test_suffolk_normal_record():
    (record,) = normalize_suffolk_docket(suffolk(sc_item()))
    assert record.jurisdiction == "suffolk-county-legislature-ny"
    assert record.record_id == "suffolk:ir-2026-1234"
    assert record.meeting_date == "2026-03-10"
    assert record.status == "adopted"
    assert record.tags == ("district:ld-02",)
    assert record.official_url == SC_URL + "i1234-26.pdf"


@pytest.mark.parametrize("district", [2, "2", "LD 2", "ld2", "District 2"])
def test_suffolk_district_formats(district):
    (record,) = normalize_suffolk_docket(suffolk(sc_item(district=district)))
    assert record.tags == ("district:ld-02",)


def test_suffolk_multiple_districts_and_alternate_host():
    item = sc_item(districts=[18, 1], url="https://www.scnylegislature.us/agenda.pdf")
    del item["district"]
    (record,) = normalize_suffolk_docket(suffolk(item))
    assert record.tags == ("district:ld-01", "district:ld-18")


@pytest.mark.parametrize(
    "previous, change", [(None, "added"), ("Introduced", "status_changed"), ("passed", "unchanged")]
)
def test_status_change_kind(previous, change):
    (record,) = normalize_suffolk_docket(suffolk(sc_item(previous_status=previous)))
    assert record.change == change


@pytest.mark.parametrize(
    "raw, status",
    [
        ("Adopted", "adopted"),
        ("PASSED", "adopted"),
        ("defeated", "failed"),
        ("Laid on the Table", "pending"),
        ("Tabled", "tabled"),
        ("Withdrawn", "withdrawn"),
        ("Vetoed", "vetoed"),
    ],
)
def test_status_vocabulary(raw, status):
    (record,) = normalize_east_hampton_docket(east_hampton(eh_item(status=raw)))
    assert record.status == status


def test_records_sorted_by_record_id_and_input_order_independent():
    items = [
        eh_item(resolution_number="2026-0500", url=EH_URL + "500"),
        eh_item(resolution_number="2026-7", url=EH_URL + "7"),
    ]
    forward = normalize_east_hampton_docket(east_hampton(*items))
    backward = normalize_east_hampton_docket(east_hampton(*reversed(items)))
    assert forward == backward
    assert [r.record_id for r in forward] == ["east-hampton:2026-0007", "east-hampton:2026-0500"]


def test_us_date_format_and_whitespace_title():
    payload = east_hampton(eh_item(title="  Set   public hearing \n on code amendment "),
                           meeting_date="03/05/2026")
    (record,) = normalize_east_hampton_docket(payload)
    assert record.meeting_date == "2026-03-05"
    assert record.title == "Set public hearing on code amendment"


def test_content_hash_is_deterministic_and_sensitive():
    first = normalize_east_hampton_docket(east_hampton(eh_item()))[0]
    again = normalize_east_hampton_docket(east_hampton(eh_item()))[0]
    changed = normalize_east_hampton_docket(east_hampton(eh_item(status="Tabled")))[0]
    assert first.content_sha256 == again.content_sha256
    assert first.content_sha256 != changed.content_sha256


def test_as_dict_is_json_compatible():
    (record,) = normalize_suffolk_docket(suffolk(sc_item()))
    data = record.as_dict()
    assert json.loads(json.dumps(data)) == data
    assert data["tags"] == ["district:ld-02"]


def test_personal_name_fields_are_not_copied():
    item = sc_item(sponsor="Placeholder Sponsor", mover="Placeholder Mover",
                   seconder="Placeholder Seconder", votes={"Placeholder Voter": "yes"})
    (record,) = normalize_suffolk_docket(suffolk(item))
    assert "Placeholder" not in json.dumps(record.as_dict())


def test_empty_docket():
    assert normalize_east_hampton_docket(east_hampton()) == ()
    assert normalize_suffolk_docket(suffolk()) == ()


@pytest.mark.parametrize(
    "url",
    [
        "http://ehamptonny.gov/file.pdf",
        "https://ehamptonny.gov.example.com/file.pdf",
        "https://notehamptonny.gov/file.pdf",
        "https://legis.suffolkcountyny.gov/file.pdf",
        "",
        None,
    ],
)
def test_east_hampton_rejects_unofficial_links(url):
    with pytest.raises(ValueError, match="url"):
        normalize_east_hampton_docket(east_hampton(eh_item(url=url)))


def test_suffolk_rejects_east_hampton_link():
    with pytest.raises(ValueError, match="url"):
        normalize_suffolk_docket(suffolk(sc_item(url=EH_URL + "1")))


@pytest.mark.parametrize("district", [0, 19, True, "LD", "two", 2.0])
def test_suffolk_rejects_invalid_district(district):
    with pytest.raises(ValueError, match="district"):
        normalize_suffolk_docket(suffolk(sc_item(district=district)))


def test_east_hampton_rejects_unknown_hamlet():
    with pytest.raises(ValueError, match="hamlet"):
        normalize_east_hampton_docket(east_hampton(eh_item(hamlet="Southampton")))


def test_rejects_non_list_tags():
    item = eh_item(hamlets="Montauk")
    with pytest.raises(ValueError, match="hamlets"):
        normalize_east_hampton_docket(east_hampton(item))


@pytest.mark.parametrize("number", ["412", "26-412", "2026-", "2026-412a"])
def test_east_hampton_rejects_bad_resolution_number(number):
    with pytest.raises(ValueError, match="resolution_number"):
        normalize_east_hampton_docket(east_hampton(eh_item(resolution_number=number)))


@pytest.mark.parametrize("number", ["1234", "1234-26", "IR-1234-26"])
def test_suffolk_rejects_bad_intro_number(number):
    with pytest.raises(ValueError, match="intro_number"):
        normalize_suffolk_docket(suffolk(sc_item(intro_number=number)))


def test_rejects_unknown_status_and_missing_title():
    with pytest.raises(ValueError, match="status"):
        normalize_suffolk_docket(suffolk(sc_item(status="Great news")))
    with pytest.raises(ValueError, match="previous_status"):
        normalize_suffolk_docket(suffolk(sc_item(previous_status="?")))
    with pytest.raises(ValueError, match="title"):
        normalize_suffolk_docket(suffolk(sc_item(title="   ")))


@pytest.mark.parametrize("meeting_date", ["2026-02-30", "March 5, 2026", None])
def test_rejects_bad_meeting_date(meeting_date):
    with pytest.raises(ValueError, match="meeting_date"):
        normalize_east_hampton_docket(east_hampton(eh_item(), meeting_date=meeting_date))


def test_rejects_duplicate_record_ids():
    items = [eh_item(), eh_item(resolution_number="2026-0412")]
    with pytest.raises(ValueError, match="duplicate"):
        normalize_east_hampton_docket(east_hampton(*items))


@pytest.mark.parametrize(
    "payload", [None, [], {"meeting_date": "2026-03-10"}, {"meeting_date": "2026-03-10", "dockets": ["x"]}]
)
def test_rejects_malformed_payload(payload):
    with pytest.raises(ValueError):
        normalize_suffolk_docket(payload)
