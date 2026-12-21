"""Deterministic tests for the Arbos policy envelope checker."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal

from subnet_contracts.arbos_policy_envelope_checker import (
    REFUSAL_CODES,
    check_quote,
    validate_envelope,
)

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)


def env(**kw):
    base = {
        "task_id": "t-1",
        "ceiling_usd": "50.00",
        "expires_at": "2026-01-02T00:00:00Z",
        "allowed_repo_prefixes": ["org/app", "org/lib"],
    }
    base.update(kw)
    return base


def quote(**kw):
    base = {
        "task_id": "t-1",
        "amount_usd": "25.00",
        "repo": "org/app",
        "visibility": "public repo",
        "acceptance": "Graded",
    }
    base.update(kw)
    return base


def code(e=None, q=None, now=NOW):
    d = check_quote(env() if e is None else e, quote() if q is None else q, now)
    assert d.allowed == (d.code == "")
    return d.code


def test_happy_path():
    assert check_quote(env(), quote(), NOW).allowed


def test_ceiling_boundary_and_exceeded():
    assert code(q=quote(amount_usd="50.00")) == ""
    assert code(q=quote(amount_usd="50.01")) == "CEILING_EXCEEDED"


def test_amount_types():
    assert code(q=quote(amount_usd=Decimal("10"))) == ""
    assert code(q=quote(amount_usd=10)) == ""
    for bad in (1.5, True, "abc", "0", "-1", "1.005", "NaN", "Infinity", " 5", None, []):
        assert code(q=quote(amount_usd=bad)) == "QUOTE_AMOUNT_INVALID", bad


def test_expiry():
    assert code(now=datetime(2026, 1, 1, 23, 59, 59, tzinfo=timezone.utc)) == ""
    assert code(now="2026-01-02T00:00:00Z") == "ENVELOPE_EXPIRED"
    assert code(now=NOW + timedelta(days=5)) == "ENVELOPE_EXPIRED"


def test_expiry_offsets_compared_in_utc():
    e = env(expires_at="2026-01-01T13:00:00+02:00")  # 11:00 UTC
    assert code(e=e) == "ENVELOPE_EXPIRED"


def test_now_invalid():
    assert code(now=datetime(2026, 1, 1)) == "NOW_INVALID"
    assert code(now="garbage") == "NOW_INVALID"
    assert code(now=None) == "NOW_INVALID"


def test_prefix_matching_on_segment_boundary():
    assert code(q=quote(repo="org/app/sub")) == ""
    assert code(q=quote(repo="org/lib")) == ""
    assert code(q=quote(repo="org/app-private")) == "QUOTE_REPO_NOT_ALLOWED"
    assert code(q=quote(repo="other/app")) == "QUOTE_REPO_NOT_ALLOWED"


def test_repo_invalid():
    for bad in ("", "/org/app", "org/app/", "org/../app", "org//app", "org\\app", " org/app", None, 3):
        assert code(q=quote(repo=bad)) == "QUOTE_REPO_INVALID", bad


def test_private_repo_and_not_graded_refused():
    assert code(q=quote(visibility="private repo")) == "QUOTE_NOT_PUBLIC_REPO"
    assert code(q=quote(visibility=None)) == "QUOTE_NOT_PUBLIC_REPO"
    assert code(q=quote(acceptance="graded")) == "QUOTE_NOT_GRADED"
    assert code(q=quote(acceptance=None)) == "QUOTE_NOT_GRADED"


def test_task_mismatch():
    assert code(q=quote(task_id="t-2")) == "QUOTE_TASK_MISMATCH"
    q = quote()
    del q["task_id"]
    assert code(q=q) == "QUOTE_TASK_MISMATCH"


def test_malformed_inputs():
    assert check_quote(None, quote(), NOW).code == "ENVELOPE_MALFORMED"
    assert check_quote(env(), "x", NOW).code == "QUOTE_MALFORMED"


def test_envelope_field_refusals():
    assert code(e=env(task_id="")) == "ENVELOPE_TASK_ID_INVALID"
    assert code(e=env(task_id=5)) == "ENVELOPE_TASK_ID_INVALID"
    for bad in (None, 0, "-5", 2.5, "x"):
        assert code(e=env(ceiling_usd=bad)) == "ENVELOPE_CEILING_INVALID", bad
    for bad in (None, "2026-01-02T00:00:00", "nope", 12):
        assert code(e=env(expires_at=bad)) == "ENVELOPE_EXPIRY_INVALID", bad
    for bad in (None, [], "org/app", [""], ["org/app", 3], ["a/../b"]):
        assert code(e=env(allowed_repo_prefixes=bad)) == "ENVELOPE_PREFIXES_INVALID", bad


def test_missing_envelope_fields_fail_closed():
    for key in ("task_id", "ceiling_usd", "expires_at", "allowed_repo_prefixes"):
        e = env()
        del e[key]
        assert not check_quote(e, quote(), NOW).allowed


def test_validate_envelope():
    assert validate_envelope(env()).allowed
    assert validate_envelope([]).code == "ENVELOPE_MALFORMED"


def test_all_codes_registered_and_deterministic():
    assert len(set(REFUSAL_CODES)) == len(REFUSAL_CODES)
    d1 = check_quote(env(), quote(amount_usd="99"), NOW)
    d2 = check_quote(env(), quote(amount_usd="99"), NOW)
    assert d1 == d2 and d1.code in REFUSAL_CODES
