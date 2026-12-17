from subnet_contracts import build_envelope, verify_payload


def test_envelope_roundtrip():
    data = b'{"ok":true}'
    env = build_envelope(data, media_type="application/json", storage_uri="hippius://bucket/obj")
    assert verify_payload(env, data) is True
    assert verify_payload(env, b'{"ok":false}') is False
