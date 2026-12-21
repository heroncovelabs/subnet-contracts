import json

import pytest

from subnet_contracts.yubot_disposition_webhook_parser import (
    DispositionEvent,
    DispositionParseError,
    SeenEventIds,
    extract_event_id,
    parse_disposition_webhook,
)


def valid(**over):
    data = {
        "event_id": "evt_001",
        "event_type": "graded.disposition",
        "schema_version": 1,
        "occurred_at_s": 1767225600,
        "submission_id": "sub-42",
        "repo_kind": "public repo",
        "disposition": "accepted",
    }
    data.update(over)
    return data


def reason(payload):
    with pytest.raises(DispositionParseError) as exc:
        parse_disposition_webhook(payload)
    return exc.value.reason


def test_parses_dict_str_and_bytes_identically():
    d = valid(note="Looks good. The Ormas team")
    a = parse_disposition_webhook(d)
    assert a == parse_disposition_webhook(json.dumps(d))
    assert a == parse_disposition_webhook(json.dumps(d).encode())
    assert isinstance(a, DispositionEvent)
    assert a.note == "Looks good. The Ormas team"


def test_note_optional():
    assert parse_disposition_webhook(valid()).note is None


@pytest.mark.parametrize("kind", ["public repo", "private repo"])
@pytest.mark.parametrize("disp", ["accepted", "rejected", "needs_changes", "deferred"])
def test_enums(kind, disp):
    e = parse_disposition_webhook(valid(repo_kind=kind, disposition=disp))
    assert (e.repo_kind, e.disposition) == (kind, disp)


@pytest.mark.parametrize("key", ["event_id", "event_type", "schema_version", "occurred_at_s",
                                 "submission_id", "repo_kind", "disposition"])
def test_missing_field(key):
    d = valid()
    del d[key]
    assert reason(d) == "missing_field"


def test_unknown_field():
    assert reason(valid(extra=1)) == "unknown_field"


@pytest.mark.parametrize("over,code", [
    ({"event_id": 5}, "invalid_type"),
    ({"event_id": ""}, "invalid_value"),
    ({"event_id": "-bad"}, "invalid_value"),
    ({"event_id": "a b"}, "invalid_value"),
    ({"event_id": "a\n"}, "invalid_value"),
    ({"event_id": "a" * 129}, "invalid_value"),
    ({"event_type": "other"}, "invalid_value"),
    ({"schema_version": 2}, "invalid_value"),
    ({"schema_version": True}, "invalid_type"),
    ({"schema_version": "1"}, "invalid_type"),
    ({"occurred_at_s": -1}, "invalid_value"),
    ({"occurred_at_s": 1.5}, "invalid_type"),
    ({"occurred_at_s": True}, "invalid_type"),
    ({"submission_id": "x/y"}, "invalid_value"),
    ({"repo_kind": "public"}, "invalid_value"),
    ({"repo_kind": None}, "invalid_type"),
    ({"disposition": "ACCEPTED"}, "invalid_value"),
    ({"note": 3}, "invalid_type"),
    ({"note": "n" * 501}, "invalid_value"),
])
def test_field_errors(over, code):
    assert reason(valid(**over)) == code


@pytest.mark.parametrize("payload,code", [
    ("{", "invalid_json"),
    ("[]", "not_an_object"),
    ("null", "not_an_object"),
    (b"\xff\xfe", "invalid_encoding"),
    (123, "invalid_payload_type"),
    (None, "invalid_payload_type"),
    ('{"event_id":"a","event_id":"b"}', "duplicate_key"),
    ('{"occurred_at_s": NaN}', "invalid_json"),
    (b" " * 70000, "payload_too_large"),
])
def test_bad_payloads(payload, code):
    assert reason(payload) == code


def test_extract_event_id():
    assert extract_event_id(json.dumps(valid(event_id="E.1:x-y"))) == "E.1:x-y"
    with pytest.raises(DispositionParseError):
        extract_event_id(valid(disposition="nope"))


def test_idempotent_tracker():
    seen = SeenEventIds()
    assert seen.accept(valid()).event_id == "evt_001"
    assert seen.accept(json.dumps(valid()).encode()) is None
    assert "evt_001" in seen and len(seen) == 1
    with pytest.raises(DispositionParseError):
        seen.accept(valid(event_id="evt_2", disposition="bad"))
    assert "evt_2" not in seen
    assert seen.accept(valid(event_id="evt_2")) is not None
