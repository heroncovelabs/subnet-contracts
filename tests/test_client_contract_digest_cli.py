import hashlib
import io
import json
from contextlib import redirect_stderr, redirect_stdout

import pytest

from subnet_contracts.client_contract_digest_cli import (
    canonical_bytes,
    contract_digest,
    main,
    verify_digest,
)

CONTRACT = {"tier": "Graded", "repos": ["public repo", "private repo"], "n": 1.0}
CANON = '{"n":1,"repos":["public repo","private repo"],"tier":"Graded"}'
DIGEST = hashlib.sha256(CANON.encode()).hexdigest()


def run(argv, stdin=None, monkeypatch=None):
    out, err = io.StringIO(), io.StringIO()
    if stdin is not None:
        monkeypatch.setattr("sys.stdin", io.StringIO(stdin))
    with redirect_stdout(out), redirect_stderr(err):
        code = main(argv)
    return code, out.getvalue(), err.getvalue()


def test_canonical_bytes_and_digest():
    assert canonical_bytes(CONTRACT) == CANON.encode("utf-8")
    assert contract_digest(CONTRACT) == DIGEST


def test_key_order_independent():
    a = {"a": 1, "b": {"x": 1, "y": 2}}
    b = {"b": {"y": 2, "x": 1}, "a": 1}
    assert contract_digest(a) == contract_digest(b)


def test_reproducible():
    assert len({contract_digest(CONTRACT) for _ in range(5)}) == 1


def test_change_alters_digest():
    assert contract_digest({"a": 1}) != contract_digest({"a": 2})


def test_unicode_utf8():
    assert canonical_bytes({"k": "\u00e9"}) == '{"k":"\u00e9"}'.encode("utf-8")


def test_verify_digest():
    assert verify_digest(CONTRACT, DIGEST.upper())
    assert verify_digest(CONTRACT, " " + DIGEST + "\n")
    assert not verify_digest(CONTRACT, "0" * 64)


def test_non_finite_rejected():
    with pytest.raises(ValueError):
        contract_digest({"a": float("nan")})


def test_cli_digest(tmp_path):
    p = tmp_path / "c.json"
    p.write_text(json.dumps(CONTRACT), encoding="utf-8")
    code, out, _ = run([str(p)])
    assert (code, out) == (0, DIGEST + "\n")


def test_cli_canonical_output(tmp_path):
    p = tmp_path / "c.json"
    p.write_text(json.dumps(CONTRACT), encoding="utf-8")
    code, out, _ = run([str(p), "--canonical"])
    assert (code, out) == (0, CANON + "\n")


def test_cli_expect_match_and_mismatch(tmp_path):
    p = tmp_path / "c.json"
    p.write_text(json.dumps(CONTRACT), encoding="utf-8")
    assert run([str(p), "--expect", DIGEST])[0] == 0
    code, _, err = run([str(p), "--expect", "0" * 64])
    assert code == 1 and "mismatch" in err


def test_cli_stdin(monkeypatch):
    code, out, _ = run(["-"], stdin='{"b":1,"a":2}', monkeypatch=monkeypatch)
    assert code == 0
    assert out.strip() == hashlib.sha256(b'{"a":2,"b":1}').hexdigest()


def test_cli_errors(tmp_path):
    assert run([str(tmp_path / "missing.json")])[0] == 2
    bad = tmp_path / "bad.json"
    bad.write_text("{nope", encoding="utf-8")
    assert run([str(bad)])[0] == 2
    nan = tmp_path / "nan.json"
    nan.write_text('{"a": NaN}', encoding="utf-8")
    assert run([str(nan)])[0] == 2
    assert run([])[0] == 2
