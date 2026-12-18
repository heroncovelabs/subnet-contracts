import copy
import json

import pytest

from subnet_contracts.sunlight.schema_drift_guard import (
    FORMATS,
    STATUSES,
    check_source_contract,
)

JSON_CONTRACT = {
    "source": "county-legislative-api",
    "format": "json",
    "records_path": ["data", "matters"],
    "id_field": "matter_id",
    "required_fields": ["matter_id", "title", "status"],
    "outage_markers": ["scheduled maintenance"],
}

HTML_CONTRACT = {
    "source": "city-clerk-agenda-portal",
    "format": "html",
    "record_tag": "tr",
    "container_id": "agenda-items",
    "id_field": "data-item-id",
    "required_fields": ["data-item-id", "data-meeting-date"],
}


def matter(matter_id, **overrides):
    record = {"matter_id": matter_id, "title": f"Ordinance {matter_id}", "status": "introduced"}
    record.update(overrides)
    return record


def json_payload(records, status=200):
    return {"status": status, "body": json.dumps({"data": {"matters": records}})}


def html_payload(rows, status=200, container="agenda-items"):
    body = "".join(
        f'<tr data-item-id="{row}" data-meeting-date="2026-03-04"><td>Item {row}</td></tr>'
        for row in rows
    )
    page = (
        "<html><body><nav><tr data-item-id='nav-1'></tr></nav>"
        f'<table id="{container}"><tbody>{body}</tbody></table>'
        "</body></html>"
    )
    return {"status": status, "body": page}


def test_constants():
    assert FORMATS == ("json", "html")
    assert STATUSES == ("ok", "drift", "outage")


def test_json_payload_matching_contract_is_ok():
    result = check_source_contract(json_payload([matter("M-2"), matter("M-1")]), JSON_CONTRACT)
    assert result == {
        "source": "county-legislative-api",
        "status": "ok",
        "reason": None,
        "record_count": 2,
        "record_ids": ["M-1", "M-2"],
        "added_ids": ["M-1", "M-2"],
        "removed_ids": [],
        "unverified_ids": [],
        "deletions_confirmed": False,
    }


def test_real_deletion_is_confirmed_when_contract_holds():
    payload = json_payload([matter("M-1"), matter("M-2"), matter("M-4")])
    result = check_source_contract(payload, JSON_CONTRACT, ["M-1", "M-2", "M-3"])
    assert result["status"] == "ok"
    assert result["removed_ids"] == ["M-3"]
    assert result["added_ids"] == ["M-4"]
    assert result["deletions_confirmed"] is True


def test_unchanged_listing_confirms_nothing():
    payload = json_payload([matter("M-1"), matter("M-2")])
    result = check_source_contract(payload, JSON_CONTRACT, {"M-1", "M-2"})
    assert result["removed_ids"] == [] and result["added_ids"] == []
    assert result["deletions_confirmed"] is False


def test_integer_ids_are_normalized_to_strings():
    contract = {**JSON_CONTRACT, "required_fields": []}
    result = check_source_contract(json_payload([{"matter_id": 10}, {"matter_id": 9}]), contract, [9, 11])
    assert result["record_ids"] == ["10", "9"]
    assert result["removed_ids"] == ["11"]


@pytest.mark.parametrize("status", [404, 500, 503, 301])
def test_non_2xx_status_is_outage_and_fails_closed(status):
    result = check_source_contract(json_payload([], status=status), JSON_CONTRACT, ["M-1", "M-2"])
    assert result["status"] == "outage"
    assert result["reason"] == f"http_status_{status}"
    assert result["removed_ids"] == []
    assert result["unverified_ids"] == ["M-1", "M-2"]
    assert result["deletions_confirmed"] is False
    assert result["record_count"] == 0 and result["record_ids"] == []


@pytest.mark.parametrize("body", ["", "   \n", None, b""])
def test_empty_body_is_outage(body):
    result = check_source_contract({"status": 200, "body": body}, JSON_CONTRACT, ["M-1"])
    assert (result["status"], result["reason"]) == ("outage", "empty_body")
    assert result["deletions_confirmed"] is False


def test_undecodable_bytes_are_outage():
    result = check_source_contract({"status": 200, "body": b"\xff\xfe\xfa"}, JSON_CONTRACT)
    assert (result["status"], result["reason"]) == ("outage", "undecodable_body")


def test_utf8_bytes_body_is_accepted():
    body = json.dumps({"data": {"matters": [matter("M-1", title="Zoning café")]}}).encode()
    result = check_source_contract({"status": 200, "body": body}, JSON_CONTRACT)
    assert result["status"] == "ok"


def test_maintenance_page_instead_of_json_is_outage():
    payload = {"status": 200, "body": "<html><h1>Service unavailable</h1></html>"}
    result = check_source_contract(payload, JSON_CONTRACT, ["M-1"])
    assert (result["status"], result["reason"]) == ("outage", "not_json")
    assert result["unverified_ids"] == ["M-1"]


def test_outage_marker_is_case_insensitive():
    payload = {"status": 200, "body": '{"message": "Scheduled Maintenance until 06:00"}'}
    result = check_source_contract(payload, JSON_CONTRACT, ["M-1"])
    assert (result["status"], result["reason"]) == ("outage", "outage_marker")


def test_moved_records_path_is_drift():
    payload = {"status": 200, "body": json.dumps({"results": [matter("M-1")]})}
    result = check_source_contract(payload, JSON_CONTRACT, ["M-1"])
    assert (result["status"], result["reason"]) == ("drift", "records_path_missing")
    assert result["removed_ids"] == []
    assert result["unverified_ids"] == ["M-1"]


def test_records_not_a_list_is_drift():
    payload = {"status": 200, "body": json.dumps({"data": {"matters": {"M-1": {}}}})}
    result = check_source_contract(payload, JSON_CONTRACT)
    assert (result["status"], result["reason"]) == ("drift", "records_not_list")


def test_non_object_record_is_drift():
    result = check_source_contract(json_payload(["M-1"]), JSON_CONTRACT)
    assert (result["status"], result["reason"]) == ("drift", "record_not_object")


def test_renamed_field_is_drift_not_deletion():
    renamed = [{"id": "M-1", "title": "t", "status": "s"}, {"id": "M-2", "title": "t", "status": "s"}]
    result = check_source_contract(json_payload(renamed), JSON_CONTRACT, ["M-1", "M-2"])
    assert (result["status"], result["reason"]) == ("drift", "required_field_missing")
    assert result["deletions_confirmed"] is False


@pytest.mark.parametrize("bad_id", [None, "", "  ", True, 1.5, ["M-1"]])
def test_invalid_record_id_is_drift(bad_id):
    contract = {**JSON_CONTRACT, "required_fields": []}
    result = check_source_contract(json_payload([{"matter_id": bad_id}]), contract)
    assert (result["status"], result["reason"]) == ("drift", "record_id_invalid")


def test_empty_listing_is_drift_by_default():
    result = check_source_contract(json_payload([]), JSON_CONTRACT, ["M-1"])
    assert (result["status"], result["reason"]) == ("drift", "too_few_records")
    assert result["unverified_ids"] == ["M-1"]


def test_empty_listing_allowed_when_min_records_is_zero():
    contract = {**JSON_CONTRACT, "min_records": 0}
    result = check_source_contract(json_payload([]), contract)
    assert result["status"] == "ok" and result["record_count"] == 0


def test_duplicate_ids_count_once_toward_min_records():
    contract = {**JSON_CONTRACT, "min_records": 2}
    result = check_source_contract(json_payload([matter("M-1"), matter("M-1")]), contract)
    assert (result["status"], result["reason"]) == ("drift", "too_few_records")


def test_mass_removal_is_drift_not_deletion():
    previous = ["M-1", "M-2", "M-3", "M-4"]
    result = check_source_contract(json_payload([matter("M-1")]), JSON_CONTRACT, previous)
    assert (result["status"], result["reason"]) == ("drift", "mass_removal")
    assert result["removed_ids"] == []
    assert result["unverified_ids"] == previous
    assert result["deletions_confirmed"] is False


def test_removal_at_threshold_is_confirmed():
    previous = ["M-1", "M-2", "M-3", "M-4"]
    payload = json_payload([matter("M-1"), matter("M-2")])
    result = check_source_contract(payload, JSON_CONTRACT, previous)
    assert result["status"] == "ok"
    assert result["removed_ids"] == ["M-3", "M-4"]


def test_max_removed_fraction_one_allows_any_removal():
    contract = {**JSON_CONTRACT, "max_removed_fraction": 1}
    result = check_source_contract(json_payload([matter("M-9")]), contract, ["M-1", "M-2"])
    assert result["status"] == "ok"
    assert result["removed_ids"] == ["M-1", "M-2"]


def test_top_level_list_without_records_path():
    contract = {**JSON_CONTRACT, "records_path": None}
    payload = {"status": 200, "body": json.dumps([matter("M-1")])}
    assert check_source_contract(payload, contract)["record_ids"] == ["M-1"]


def test_html_payload_matching_contract_is_ok():
    result = check_source_contract(html_payload(["A-2", "A-1"]), HTML_CONTRACT, ["A-1", "A-3"])
    assert result["status"] == "ok"
    assert result["record_ids"] == ["A-1", "A-2"]
    assert result["removed_ids"] == ["A-3"]
    assert result["added_ids"] == ["A-2"]
    assert result["deletions_confirmed"] is True


def test_html_rows_outside_container_are_ignored():
    result = check_source_contract(html_payload(["A-1"]), HTML_CONTRACT)
    assert "nav-1" not in result["record_ids"]


def test_html_container_tracks_void_and_unclosed_children():
    page = (
        '<div id="agenda-items"><p>Notice<br><img src="x.png">'
        '<tr data-item-id="A-1" data-meeting-date="2026-03-04"></tr></div>'
        '<tr data-item-id="A-9" data-meeting-date="2026-03-04"></tr>'
    )
    result = check_source_contract({"status": 200, "body": page}, HTML_CONTRACT)
    assert result["record_ids"] == ["A-1"]


def test_html_redesign_without_container_is_drift():
    result = check_source_contract(html_payload(["A-1"], container="meeting-list"), HTML_CONTRACT, ["A-1"])
    assert (result["status"], result["reason"]) == ("drift", "container_missing")
    assert result["unverified_ids"] == ["A-1"]


def test_html_missing_required_attribute_is_drift():
    page = '<table id="agenda-items"><tr data-item-id="A-1"></tr></table>'
    result = check_source_contract({"status": 200, "body": page}, HTML_CONTRACT)
    assert (result["status"], result["reason"]) == ("drift", "required_field_missing")


def test_html_without_container_id_scans_whole_page():
    contract = {k: v for k, v in HTML_CONTRACT.items() if k != "container_id"}
    contract["required_fields"] = []
    result = check_source_contract(html_payload(["A-1"]), contract)
    assert result["record_ids"] == ["A-1", "nav-1"]


def test_html_outage_status_fails_closed():
    result = check_source_contract(html_payload(["A-1"], status=502), HTML_CONTRACT, ["A-1"])
    assert result["status"] == "outage"
    assert result["deletions_confirmed"] is False


def test_inputs_are_not_mutated_and_output_is_deterministic():
    payload = json_payload([matter("M-2"), matter("M-1")])
    contract = copy.deepcopy(JSON_CONTRACT)
    previous = ["M-3", "M-1"]
    snapshot = copy.deepcopy((payload, contract, previous))
    first = check_source_contract(payload, contract, previous)
    second = check_source_contract(payload, contract, previous)
    assert first == second
    assert (payload, contract, previous) == snapshot
    json.dumps(first)


@pytest.mark.parametrize(
    "override",
    [
        {"source": ""},
        {"format": "xml"},
        {"id_field": ""},
        {"min_records": -1},
        {"min_records": True},
        {"max_removed_fraction": 1.5},
        {"max_removed_fraction": "0.5"},
        {"required_fields": [""]},
        {"record_tag": ""},
        {"container_id": ""},
    ],
)
def test_invalid_contract_raises_value_error(override):
    with pytest.raises(ValueError):
        check_source_contract(json_payload([matter("M-1")]), {**JSON_CONTRACT, **override})


def test_invalid_contract_types_raise_type_error():
    with pytest.raises(TypeError):
        check_source_contract(json_payload([]), ["not", "a", "mapping"])
    with pytest.raises(TypeError):
        check_source_contract(json_payload([]), {**JSON_CONTRACT, "required_fields": "title"})


def test_invalid_payload_envelope_raises():
    with pytest.raises(TypeError):
        check_source_contract("body", JSON_CONTRACT)
    with pytest.raises(ValueError):
        check_source_contract({"status": "200", "body": "[]"}, JSON_CONTRACT)
    with pytest.raises(TypeError):
        check_source_contract({"status": 200, "body": 42}, JSON_CONTRACT)


def test_invalid_previous_ids_raise():
    with pytest.raises(TypeError):
        check_source_contract(json_payload([matter("M-1")]), JSON_CONTRACT, "M-1")
    with pytest.raises(ValueError):
        check_source_contract(json_payload([matter("M-1")]), JSON_CONTRACT, ["M-1", None])
