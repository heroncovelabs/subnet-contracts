"""Deterministic tests for the Teutonic frozen baseline lockfile."""

import copy
import hashlib
import json
from decimal import Decimal

import pytest

from subnet_contracts import teutonic_baseline_lockfile as tl
from subnet_contracts.teutonic_baseline_lockfile import LockfileError

D1 = hashlib.sha256(b"suite-a").hexdigest()
D2 = hashlib.sha256(b"suite-b").hexdigest()


def suites():
    return [
        {"name": "zeta", "sha256": D2, "pass_rate": "0.5", "tolerance": "0.05"},
        {"name": "alpha", "sha256": D1, "pass_rate": Decimal("0.9250"), "tolerance": 0},
    ]


def test_build_sorted_and_digest():
    lock = tl.build_lockfile(suites())
    assert [s["name"] for s in lock["suites"]] == ["alpha", "zeta"]
    assert lock["suites"][0]["pass_rate"] == "0.9250"
    assert lock["suites"][0]["tolerance"] == "0"
    assert len(lock["lock_digest"]) == 64


def test_deterministic_text():
    a = tl.dumps_lockfile(suites())
    b = tl.dumps_lockfile(list(reversed(suites())))
    assert a == b and a.endswith("\n")


def test_roundtrip_text_and_file(tmp_path):
    text = tl.dumps_lockfile(suites())
    lock = tl.loads_lockfile(text)
    assert tl.dumps_lockfile(lock) == text
    p = tmp_path / "baseline.lock.json"
    assert tl.write_lockfile(p, suites()) == text
    assert tl.read_lockfile(p) == lock
    assert tl.loads_lockfile(text.encode()) == lock
    assert json.loads(p.read_text())["schema"] == tl.SCHEMA


def test_tampered_content_detected():
    doc = copy.deepcopy(tl.build_lockfile(suites()))
    doc["suites"][0]["pass_rate"] = "0.99"
    with pytest.raises(LockfileError, match="lock_digest mismatch"):
        tl.loads_lockfile_obj(doc)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda d: d.update(schema="x"),
        lambda d: d.update(extra=1),
        lambda d: d.pop("lock_digest"),
        lambda d: d.update(lock_digest="ABC"),
        lambda d: d.update(suites=[]),
        lambda d: d.update(suites="abc"),
        lambda d: d["suites"][0].update(sha256="g" * 64),
        lambda d: d["suites"][0].update(sha256=D1.upper()),
        lambda d: d["suites"][0].update(name="bad name"),
        lambda d: d["suites"][0].update(pass_rate="1.1"),
        lambda d: d["suites"][0].update(pass_rate="-0.1"),
        lambda d: d["suites"][0].update(pass_rate=0.5),
        lambda d: d["suites"][0].update(pass_rate=True),
        lambda d: d["suites"][0].update(pass_rate="NaN"),
        lambda d: d["suites"][0].update(tolerance="abc"),
        lambda d: d["suites"][0].update(bogus=1),
        lambda d: d["suites"][0].pop("tolerance"),
        lambda d: d["suites"].__setitem__(1, dict(d["suites"][0])),
        lambda d: d["suites"].__setitem__(1, 5),
    ],
)
def test_invalid_documents(mutate):
    doc = copy.deepcopy(tl.build_lockfile(suites()))
    mutate(doc)
    with pytest.raises(LockfileError):
        tl.loads_lockfile_obj(doc)


def test_non_object_and_bad_json():
    with pytest.raises(LockfileError):
        tl.loads_lockfile_obj([])
    with pytest.raises(LockfileError, match="invalid JSON"):
        tl.loads_lockfile("{")
    with pytest.raises(LockfileError, match="UTF-8"):
        tl.loads_lockfile(b"\xff")
    with pytest.raises(LockfileError, match="duplicate key"):
        tl.loads_lockfile('{"schema":"a","schema":"b"}')
    with pytest.raises(LockfileError, match="constant"):
        tl.loads_lockfile('{"schema": NaN}')


def test_build_rejects_duplicates():
    s = suites()
    s[0]["name"] = "alpha"
    with pytest.raises(LockfileError, match="duplicate"):
        tl.build_lockfile(s)


def test_inputs_not_mutated():
    s = suites()
    before = copy.deepcopy(s)
    tl.build_lockfile(s)
    assert s == before


def test_verify_suite_digest():
    lock = tl.build_lockfile(suites())
    assert tl.verify_suite_digest(lock, "alpha", b"suite-a")
    assert not tl.verify_suite_digest(lock, "alpha", b"suite-b")
    with pytest.raises(LockfileError, match="not in lockfile"):
        tl.verify_suite_digest(lock, "nope", b"")


def test_verify_results_ok_and_boundary():
    lock = tl.build_lockfile(suites())
    obs = {
        "alpha": {"sha256": D1, "pass_rate": "0.9250"},
        "zeta": {"sha256": D2, "pass_rate": "0.55"},
    }
    assert tl.verify_results(lock, obs) == []
    obs["zeta"]["pass_rate"] = "0.45"
    assert tl.verify_results(lock, obs) == []
    obs["zeta"]["pass_rate"] = "0.5501"
    assert tl.verify_results(lock, obs) == ["zeta: pass_rate outside tolerance"]


def test_verify_results_problems_sorted():
    lock = tl.build_lockfile(suites())
    obs = {
        "alpha": {"sha256": D2, "pass_rate": "0.9"},
        "extra": {"sha256": D1, "pass_rate": "1"},
    }
    assert tl.verify_results(lock, obs) == [
        "extra: not in lockfile",
        "alpha: sha256 mismatch",
        "alpha: pass_rate outside tolerance",
        "zeta: missing result",
    ]


def test_verify_results_bad_rate():
    lock = tl.build_lockfile(suites())
    obs = {
        "alpha": {"sha256": D1, "pass_rate": 0.9},
        "zeta": {"sha256": D2},
    }
    out = tl.verify_results(lock, obs)
    assert len(out) == 2 and all("pass_rate" in p for p in out)
