import copy

import pytest

from subnet_contracts.disposition_audit_trail import (
    GENESIS_HASH,
    append_disposition,
    verify_trail,
)

D1 = "a" * 64
D2 = "b" * 64


def _add(trail, digest=D1, decision="accepted", rid="rcpt-1", ts="2026-01-01T00:00:00Z"):
    return append_disposition(
        trail, contract_digest=digest, decision=decision, receipt_id=rid, timestamp_utc=ts
    )


def _build():
    t = _add([])
    t = _add(t, D2, "rejected", "rcpt-2", "2026-01-02T00:00:00Z")
    return _add(t, D1, "deferred", "rcpt-3", "2026-01-03T00:00:00Z")


def test_empty_valid():
    r = verify_trail([])
    assert r == {"valid": True, "length": 0, "head_hash": None, "errors": []}


def test_chain_and_determinism():
    t = _build()
    assert t[0]["previous_hash"] == GENESIS_HASH
    assert t[1]["previous_hash"] == t[0]["entry_hash"]
    assert t == _build()
    r = verify_trail(t)
    assert r["valid"] and r["length"] == 3 and r["head_hash"] == t[2]["entry_hash"]


def test_append_does_not_mutate():
    t = _add([])
    snap = copy.deepcopy(t)
    t2 = _add(t, rid="rcpt-9")
    assert t == snap and len(t2) == 2
    t2[0]["decision"] = "rejected"
    assert t == snap


@pytest.mark.parametrize(
    "field,value",
    [
        ("decision", "accepted"),
        ("receipt_id", "rcpt-x"),
        ("contract_digest", "c" * 64),
        ("timestamp_utc", "2027-01-01T00:00:00Z"),
        ("index", 7),
        ("entry_hash", "d" * 64),
        ("previous_hash", "d" * 64),
    ],
)
def test_tamper_detected(field, value):
    t = _build()
    t[1][field] = value
    r = verify_trail(t)
    assert not r["valid"] and r["errors"]


def test_removed_middle_and_reorder():
    t = _build()
    assert not verify_trail([t[0], t[2]])["valid"]
    assert not verify_trail([t[1], t[0], t[2]])["valid"]


def test_truncation_prefix_valid():
    assert verify_trail(_build()[:2])["valid"]


def test_malformed_entries():
    t = _build()
    del t[0]["receipt_id"]
    assert not verify_trail(t)["valid"]
    t = _build()
    t[0]["extra"] = 1
    assert any("unexpected" in e for e in verify_trail(t)["errors"])
    assert not verify_trail(["x"])["valid"]
    assert not verify_trail("nope")["valid"]
    t = _build()
    t[0]["index"] = True
    assert not verify_trail(t)["valid"]


@pytest.mark.parametrize(
    "kwargs,exc",
    [
        ({"contract_digest": "xyz"}, ValueError),
        ({"contract_digest": "A" * 64}, ValueError),
        ({"contract_digest": 5}, TypeError),
        ({"decision": "maybe"}, ValueError),
        ({"decision": None}, TypeError),
        ({"receipt_id": ""}, ValueError),
        ({"receipt_id": "bad id"}, ValueError),
        ({"timestamp_utc": "  "}, ValueError),
        ({"timestamp_utc": 1}, TypeError),
    ],
)
def test_invalid_inputs(kwargs, exc):
    args = dict(
        contract_digest=D1, decision="accepted", receipt_id="r1", timestamp_utc="2026-01-01T00:00:00Z"
    )
    args.update(kwargs)
    with pytest.raises(exc):
        append_disposition([], **args)


def test_non_list_and_tampered_chain_rejected():
    with pytest.raises(TypeError):
        _add("x")
    t = _add([])
    t[0]["decision"] = "rejected"
    with pytest.raises(ValueError):
        _add(t)
