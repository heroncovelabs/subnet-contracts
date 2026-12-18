import copy
import hashlib
import json

import pytest

from subnet_contracts import build_envelope
from subnet_contracts.envelope_chain import link_envelopes, verify_envelope_chain

PAYLOADS = [b'{"step":1}', b'{"step":2}', b'{"step":3}']


def _envelopes():
    return [
        build_envelope(payload, media_type="application/json", storage_uri=f"hippius://bucket/{i}")
        for i, payload in enumerate(PAYLOADS)
    ]


def _chain():
    return link_envelopes(_envelopes())


def _digest(link):
    body = {key: value for key, value in link.items() if key != "envelope_sha256"}
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def test_link_envelopes_builds_hash_linked_chain():
    envelopes = _envelopes()
    chain = link_envelopes(envelopes)
    assert len(chain) == 3
    assert chain[0]["prev_envelope_sha256"] is None
    for i, (link, envelope) in enumerate(zip(chain, envelopes)):
        assert set(link) == {
            "schema_version",
            "sha256",
            "size_bytes",
            "media_type",
            "storage_uri",
            "prev_envelope_sha256",
            "envelope_sha256",
        }
        assert link["sha256"] == envelope.sha256
        assert link["size_bytes"] == envelope.size_bytes
        assert link["storage_uri"] == envelope.storage_uri
        assert link["envelope_sha256"] == _digest(link)
        if i:
            assert link["prev_envelope_sha256"] == chain[i - 1]["envelope_sha256"]


def test_link_envelopes_is_deterministic():
    assert _chain() == _chain()
    assert json.dumps(_chain(), sort_keys=True) == json.dumps(_chain(), sort_keys=True)


def test_link_envelopes_accepts_mappings_and_ignores_extra_keys():
    from_objects = _chain()
    mappings = [dict(vars(envelope), note="ignored") for envelope in _envelopes()]
    assert link_envelopes(mappings) == from_objects


def test_link_envelopes_accepts_generator():
    assert link_envelopes(envelope for envelope in _envelopes()) == _chain()


def test_link_envelopes_empty_and_single():
    assert link_envelopes([]) == []
    chain = link_envelopes(_envelopes()[:1])
    assert len(chain) == 1
    assert chain[0]["prev_envelope_sha256"] is None


def test_same_envelope_at_different_positions_gets_distinct_digests():
    envelope = _envelopes()[0]
    chain = link_envelopes([envelope, envelope])
    assert chain[0]["envelope_sha256"] != chain[1]["envelope_sha256"]
    assert verify_envelope_chain(chain)["valid"] is True


def test_link_envelopes_order_matters():
    forward = link_envelopes(_envelopes())
    backward = link_envelopes(list(reversed(_envelopes())))
    assert forward[-1]["envelope_sha256"] != backward[-1]["envelope_sha256"]


@pytest.mark.parametrize("bad", ["abc", b"abc", {"sha256": "x"}, None, 5])
def test_link_envelopes_rejects_non_iterable_of_envelopes(bad):
    with pytest.raises(TypeError):
        link_envelopes(bad)


def test_link_envelopes_rejects_non_envelope_item():
    with pytest.raises(TypeError, match=r"envelopes\[1\]"):
        link_envelopes([_envelopes()[0], 42])


def test_link_envelopes_rejects_missing_fields():
    mapping = dict(vars(_envelopes()[0]))
    del mapping["sha256"]
    with pytest.raises(ValueError, match="missing fields sha256"):
        link_envelopes([mapping])


@pytest.mark.parametrize(
    "field,value",
    [
        ("sha256", "ABC"),
        ("sha256", "A" * 64),
        ("size_bytes", -1),
        ("size_bytes", True),
        ("size_bytes", "11"),
        ("media_type", ""),
        ("storage_uri", None),
        ("schema_version", 1),
    ],
)
def test_link_envelopes_rejects_malformed_fields(field, value):
    mapping = dict(vars(_envelopes()[0]), **{field: value})
    with pytest.raises(ValueError, match=rf"envelopes\[0\]\.{field}"):
        link_envelopes([mapping])


def test_verify_valid_chain():
    chain = _chain()
    assert verify_envelope_chain(chain) == {
        "valid": True,
        "length": 3,
        "head_sha256": chain[-1]["envelope_sha256"],
        "errors": [],
    }


def test_verify_accepts_tuple():
    assert verify_envelope_chain(tuple(_chain()))["valid"] is True


def test_verify_empty_chain():
    assert verify_envelope_chain([]) == {
        "valid": True,
        "length": 0,
        "head_sha256": None,
        "errors": [],
    }


def test_verify_survives_json_roundtrip():
    chain = json.loads(json.dumps(_chain()))
    assert verify_envelope_chain(chain)["valid"] is True


def test_verify_does_not_mutate_input():
    chain = _chain()
    snapshot = copy.deepcopy(chain)
    verify_envelope_chain(chain)
    assert chain == snapshot


def test_verify_detects_tampered_payload_digest():
    chain = _chain()
    chain[1]["sha256"] = hashlib.sha256(b"tampered").hexdigest()
    result = verify_envelope_chain(chain)
    assert result["valid"] is False
    assert result["head_sha256"] is None
    assert result["errors"] == ["chain[1].envelope_sha256: does not match recomputed digest"]


def test_verify_detects_rehashed_tampered_link():
    chain = _chain()
    chain[1]["storage_uri"] = "hippius://evil/obj"
    chain[1]["envelope_sha256"] = _digest(chain[1])
    result = verify_envelope_chain(chain)
    assert result["valid"] is False
    assert result["errors"] == [
        "chain[2].prev_envelope_sha256: does not match chain[1].envelope_sha256"
    ]


def test_verify_detects_reordered_links():
    chain = _chain()
    chain[1], chain[2] = chain[2], chain[1]
    result = verify_envelope_chain(chain)
    assert result["valid"] is False
    assert result["errors"] == [
        "chain[1].prev_envelope_sha256: does not match chain[0].envelope_sha256",
        "chain[2].prev_envelope_sha256: does not match chain[1].envelope_sha256",
    ]


def test_verify_detects_removed_link():
    chain = _chain()
    del chain[1]
    result = verify_envelope_chain(chain)
    assert result["valid"] is False
    assert result["length"] == 2
    assert result["errors"] == [
        "chain[1].prev_envelope_sha256: does not match chain[0].envelope_sha256"
    ]


def test_verify_detects_truncated_head():
    chain = _chain()[1:]
    result = verify_envelope_chain(chain)
    assert result["valid"] is False
    assert result["errors"] == ["chain[0].prev_envelope_sha256: first link must be None"]


def test_verify_reports_non_mapping_link():
    chain = _chain()
    chain[1] = "not a link"
    result = verify_envelope_chain(chain)
    assert result["valid"] is False
    assert result["errors"] == [
        "chain[1]: must be a mapping",
        "chain[2].prev_envelope_sha256: does not match chain[1].envelope_sha256",
    ]


def test_verify_reports_missing_fields():
    chain = _chain()
    del chain[0]["prev_envelope_sha256"]
    del chain[0]["media_type"]
    result = verify_envelope_chain(chain)
    assert result["valid"] is False
    assert result["errors"] == ["chain[0]: missing fields media_type, prev_envelope_sha256"]


def test_verify_reports_malformed_fields():
    chain = _chain()[:1]
    chain[0]["size_bytes"] = -5
    chain[0]["envelope_sha256"] = _digest(chain[0])
    result = verify_envelope_chain(chain)
    assert result["valid"] is False
    assert result["errors"] == ["chain[0].size_bytes: must be a non-negative integer"]


def test_verify_reports_unhashable_link_content():
    chain = _chain()
    chain[0]["media_type"] = object()
    result = verify_envelope_chain(chain)
    assert result["valid"] is False
    assert result["errors"] == [
        "chain[0].media_type: must be a non-empty string",
        "chain[0].envelope_sha256: does not match recomputed digest",
    ]


@pytest.mark.parametrize("bad", [None, "chain", {"a": 1}, iter([])])
def test_verify_rejects_non_sequence(bad):
    with pytest.raises(TypeError):
        verify_envelope_chain(bad)
