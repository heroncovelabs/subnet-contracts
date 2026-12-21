from __future__ import annotations

import copy

import pytest

from subnet_contracts.arbos_project_sync_state import (
    ACCEPTED,
    DEFAULT_SETTLEMENT_STATE,
    PENDING,
    REJECTED,
    SETTLEMENT_STATES,
    SYNC_STATE_SCHEMA_VERSION,
    WITHDRAWN,
    SyncEntry,
    next_sync_state,
    summarize_sync_state,
    validate_entry,
    validate_state,
)

DIGEST_A = "a" * 64
DIGEST_B = "b" * 64
DIGEST_C = "c" * 64


def _entry(backlog_id="backlog-1", job=None, digest=None, state=None):
    """Build a mapping entry, omitting the keys that were not given."""
    entry = {"backlog_id": backlog_id}
    if job is not None:
        entry["graded_job_id"] = job
    if digest is not None:
        entry["contract_digest"] = digest
    if state is not None:
        entry["settlement_state"] = state
    return entry


def _settled(backlog_id="b1", job="j1", digest=DIGEST_A, state=ACCEPTED):
    """Build a settled entry with both remote fields recorded."""
    return _entry(backlog_id, job=job, digest=digest, state=state)


def _pending(backlog_id="b1", job="j1", digest=DIGEST_A):
    """Build a pending entry with both remote fields recorded."""
    return _entry(backlog_id, job=job, digest=digest, state=PENDING)


def _wave(*entries, wave_id=None):
    """Build a fresh wave state from entries."""
    return next_sync_state(None, entries, wave_id=wave_id)


def _state_fields(wave_id=None, entries=()):
    """Build a bare sync state mapping."""
    return {"schema_version": 1, "wave_id": wave_id, "entries": list(entries)}


# --------------------------------------------------------------------------
# validate_entry


def test_validate_entry_defaults_missing_optional_fields():
    entry = validate_entry({"backlog_id": "backlog-1"})
    assert entry == SyncEntry(
        backlog_id="backlog-1",
        graded_job_id=None,
        contract_digest=None,
        settlement_state=PENDING,
    )
    assert entry.to_dict() == {
        "backlog_id": "backlog-1",
        "graded_job_id": None,
        "contract_digest": None,
        "settlement_state": PENDING,
    }


def test_validate_entry_normalizes_whitespace_and_digest():
    entry = validate_entry(
        {
            "backlog_id": "  backlog\t 1  ",
            "graded_job_id": "  graded  job  7 ",
            "contract_digest": "0x" + DIGEST_A.upper(),
            "settlement_state": "  ACCEPTED ",
        }
    )
    assert entry.backlog_id == "backlog 1"
    assert entry.graded_job_id == "graded job 7"
    assert entry.contract_digest == DIGEST_A
    assert entry.settlement_state == ACCEPTED


def test_validate_entry_accepts_integer_identifiers():
    entry = validate_entry({"backlog_id": 7, "graded_job_id": 8})
    assert entry.backlog_id == "7"
    assert entry.graded_job_id == "8"


def test_validate_entry_settlement_state_is_case_folded():
    for state in SETTLEMENT_STATES:
        entry = {
            "backlog_id": "b",
            "graded_job_id": "j",
            "contract_digest": DIGEST_A,
            "settlement_state": state.upper(),
        }
        assert validate_entry(entry).settlement_state == state


def test_validate_entry_accepts_sync_entry_and_attribute_object():
    original = SyncEntry("b", "j", DIGEST_A, ACCEPTED)
    assert validate_entry(original) is not original
    assert validate_entry(original) == original

    class Row:
        backlog_id = " b "
        graded_job_id = " j "
        contract_digest = DIGEST_A.upper()
        settlement_state = "Accepted"

    assert validate_entry(Row()) == original

    class Bare:
        backlog_id = "b"
        settlement_state = "pending"

    assert validate_entry(Bare()).graded_job_id is None


def test_validate_entry_ignores_unknown_keys_and_does_not_mutate():
    raw = {"backlog_id": "b", "settlement_state": "pending", "note": "ignored"}
    snapshot = copy.deepcopy(raw)
    validate_entry(raw)
    assert raw == snapshot


def test_validate_entry_string_digest_is_case_insensitive_and_0x_prefixed():
    for text in (DIGEST_A, DIGEST_A.upper(), "0x" + DIGEST_A, "0X" + DIGEST_A.upper()):
        entry = {"backlog_id": "b", "graded_job_id": "j", "contract_digest": text}
        assert validate_entry(entry).contract_digest == DIGEST_A


def test_validate_entry_pending_may_carry_job_and_digest():
    entry = validate_entry(_entry(job="j", digest=DIGEST_A, state="pending"))
    assert entry.graded_job_id == "j"
    assert entry.contract_digest == DIGEST_A
    assert entry.settlement_state == PENDING


def test_validate_entry_rejects_contract_digest_without_job():
    with pytest.raises(ValueError, match="contract_digest requires a graded_job_id"):
        validate_entry(_entry(digest=DIGEST_A))


@pytest.mark.parametrize("state", [ACCEPTED, REJECTED, WITHDRAWN])
def test_validate_entry_non_pending_requires_job_and_digest(state):
    # Neither remote field recorded: both are reported as missing.
    with pytest.raises(ValueError, match="requires graded_job_id and contract_digest"):
        validate_entry(_entry(state=state))
    # Only the job recorded: the contract digest is missing.
    with pytest.raises(ValueError, match="requires contract_digest"):
        validate_entry(_entry(job="j", state=state))
    # Only the digest recorded: the job is missing and is reported first.
    with pytest.raises(ValueError, match="requires graded_job_id"):
        validate_entry(_entry(digest=DIGEST_A, state=state))


def test_validate_entry_error_index_prefix():
    with pytest.raises(ValueError, match=r"^entries\[3\]\.backlog_id"):
        validate_entry({"backlog_id": "   "}, index=3)


def test_validate_entry_rejects_bad_types():
    with pytest.raises(TypeError):
        validate_entry(None)
    with pytest.raises(TypeError):
        validate_entry({"backlog_id": 1.5})
    with pytest.raises(TypeError):
        validate_entry({"backlog_id": ["b"]})
    with pytest.raises(TypeError):
        validate_entry({"backlog_id": "b", "graded_job_id": []})
    with pytest.raises(TypeError):
        validate_entry({"backlog_id": "b", "contract_digest": 5})
    with pytest.raises(TypeError):
        validate_entry({"backlog_id": "b", "settlement_state": 3})


def test_validate_entry_rejects_bool_identifiers():
    with pytest.raises(TypeError, match="backlog_id"):
        validate_entry({"backlog_id": True})
    with pytest.raises(TypeError, match="graded_job_id"):
        validate_entry({"backlog_id": "b", "graded_job_id": False})


def test_validate_entry_rejects_blank_ids():
    with pytest.raises(ValueError, match="non-empty"):
        validate_entry({"backlog_id": "   "})
    with pytest.raises(ValueError, match="non-empty"):
        validate_entry({"backlog_id": "b", "graded_job_id": "  "})
    with pytest.raises(ValueError, match="non-empty"):
        validate_entry(
            {"backlog_id": "b", "graded_job_id": "j", "contract_digest": " "}
        )


def test_validate_entry_rejects_invalid_digest():
    for bad in (
        "a" * 63,
        "a" * 65,
        "g" * 64,
        "sha256:" + DIGEST_A,
        "0x" + "a" * 63,
        "a" * 32 + "-" + "a" * 31,
    ):
        entry = {"backlog_id": "b", "graded_job_id": "j", "contract_digest": bad}
        with pytest.raises(ValueError, match="64-character hex digest"):
            validate_entry(entry)


def test_validate_entry_rejects_unknown_settlement_state():
    with pytest.raises(ValueError, match="settlement_state"):
        validate_entry({"backlog_id": "b", "settlement_state": "disputed"})


def test_validate_entry_error_is_reported_for_first_bad_field():
    with pytest.raises(TypeError, match=r"entries\[1\]\.graded_job_id"):
        validate_entry({"backlog_id": "b", "graded_job_id": 1.0}, index=1)


# --------------------------------------------------------------------------
# next_sync_state: fresh waves


def test_next_sync_state_fresh_wave_returns_sorted_schema():
    entries = [
        _entry("b3", job="j3", digest=DIGEST_C, state="accepted"),
        _entry("b1"),
        _entry("b2", job="j2", digest=DIGEST_B, state="pending"),
    ]
    state = next_sync_state(None, entries, wave_id="wave-2026-01")
    assert state == {
        "schema_version": SYNC_STATE_SCHEMA_VERSION,
        "wave_id": "wave-2026-01",
        "entries": [
            {
                "backlog_id": "b1",
                "graded_job_id": None,
                "contract_digest": None,
                "settlement_state": "pending",
            },
            {
                "backlog_id": "b2",
                "graded_job_id": "j2",
                "contract_digest": DIGEST_B,
                "settlement_state": "pending",
            },
            {
                "backlog_id": "b3",
                "graded_job_id": "j3",
                "contract_digest": DIGEST_C,
                "settlement_state": "accepted",
            },
        ],
        "counts": {"total": 3, "settled": 1},
    }
    assert state["schema_version"] == 1


def test_next_sync_state_empty_wave():
    assert next_sync_state(None, []) == {
        "schema_version": 1,
        "wave_id": None,
        "entries": [],
        "counts": {"total": 0, "settled": 0},
    }
    assert next_sync_state(None, (), wave_id="empty") == {
        "schema_version": 1,
        "wave_id": "empty",
        "entries": [],
        "counts": {"total": 0, "settled": 0},
    }


def test_next_sync_state_is_order_independent():
    entries = [
        _entry("b2", job="j2", digest=DIGEST_B, state="rejected"),
        _entry("b1"),
        _entry("b3", job="j3", digest=DIGEST_C, state="withdrawn"),
    ]
    first = next_sync_state(None, entries, wave_id="w")
    second = next_sync_state(None, list(reversed(entries)), wave_id="w")
    assert first == second
    assert [row["backlog_id"] for row in first["entries"]] == ["b1", "b2", "b3"]


def test_next_sync_state_sorts_ids_by_code_point():
    entries = [_entry("b"), _entry("A"), _entry("a"), _entry("10"), _entry("2")]
    state = next_sync_state(None, entries)
    assert [row["backlog_id"] for row in state["entries"]] == [
        "10",
        "2",
        "A",
        "a",
        "b",
    ]


def test_next_sync_state_does_not_mutate_inputs():
    entries = [_entry("b2", job="j2", digest=DIGEST_B, state="accepted"), _entry("b1")]
    snapshot = copy.deepcopy(entries)
    state = next_sync_state(None, entries, wave_id="w")
    state["entries"][0]["settlement_state"] = "withdrawn"
    state["counts"]["total"] = 99
    assert entries == snapshot


def test_next_sync_state_wave_id_normalized_and_blank_rejected():
    assert next_sync_state(None, [], wave_id="  wave   1 ")["wave_id"] == "wave 1"
    with pytest.raises(ValueError, match="wave_id"):
        next_sync_state(None, [], wave_id="   ")
    with pytest.raises(TypeError, match="wave_id"):
        next_sync_state(None, [], wave_id=5)


def test_next_sync_state_rejects_non_iterable_entries():
    for bad in ({"backlog_id": "b"}, "b", b"b", 5):
        with pytest.raises(TypeError, match="iterable"):
            next_sync_state(None, bad)


# --------------------------------------------------------------------------
# duplicate detection


def test_next_sync_state_rejects_duplicate_backlog_id():
    entries = [_entry("b1"), _entry("b1", job="j1")]
    with pytest.raises(ValueError, match="duplicate backlog_id 'b1'"):
        next_sync_state(None, entries)


def test_next_sync_state_backlog_ids_compare_after_normalization():
    entries = [_entry("b 1"), _entry("  b   1 ")]
    with pytest.raises(ValueError, match="duplicate backlog_id"):
        next_sync_state(None, entries)


def test_next_sync_state_backlog_ids_are_case_sensitive():
    state = next_sync_state(None, [_entry("b1"), _entry("B1")])
    assert [row["backlog_id"] for row in state["entries"]] == ["B1", "b1"]


def test_next_sync_state_rejects_duplicate_graded_job_id():
    entries = [
        _entry("b1", job="j1", digest=DIGEST_A),
        _entry("b2", job="j1", digest=DIGEST_B),
    ]
    with pytest.raises(ValueError, match="duplicate graded_job_id 'j1'"):
        next_sync_state(None, entries)


def test_next_sync_state_allows_repeated_none_job_ids():
    state = next_sync_state(None, [_entry("b1"), _entry("b2")])
    assert [row["graded_job_id"] for row in state["entries"]] == [None, None]


# --------------------------------------------------------------------------
# validate_state


def test_validate_state_round_trips_generated_state():
    state = next_sync_state(
        None,
        [_entry("b1"), _entry("b2", job="j2", digest=DIGEST_B, state="accepted")],
        wave_id="w",
    )
    wave_id, entries = validate_state(state)
    assert wave_id == "w"
    assert entries == [
        SyncEntry("b1", None, None, PENDING),
        SyncEntry("b2", "j2", DIGEST_B, ACCEPTED),
    ]


def test_validate_state_accepts_attribute_object():
    class State:
        schema_version = 1
        wave_id = " w "
        entries = (_entry("b1"),)

    wave_id, entries = validate_state(State())
    assert wave_id == "w"
    assert entries == [SyncEntry("b1", None, None, PENDING)]


def test_validate_state_rejects_bad_containers():
    for bad in (5, "state", b"state", []):
        with pytest.raises(TypeError, match="state must be a mapping"):
            validate_state(bad)


def test_validate_state_rejects_wrong_schema_version():
    for version in ("1", None, True, 1.0):
        with pytest.raises(TypeError, match="schema_version"):
            validate_state({"schema_version": version, "wave_id": None, "entries": []})
    with pytest.raises(TypeError, match="schema_version"):
        validate_state({"wave_id": None, "entries": []})
    with pytest.raises(ValueError, match="schema_version"):
        validate_state({"schema_version": 2, "wave_id": None, "entries": []})


def test_validate_state_rejects_unknown_keys():
    bad = _state_fields()
    bad["extra"] = 1
    with pytest.raises(ValueError, match="unknown keys"):
        validate_state(bad)


def test_validate_state_does_not_require_counts():
    wave_id, entries = validate_state(_state_fields())
    assert wave_id is None
    assert entries == []


def test_validate_state_rejects_inconsistent_entries():
    bad = {
        "schema_version": 1,
        "wave_id": None,
        "entries": [{"backlog_id": "b", "settlement_state": "accepted"}],
    }
    with pytest.raises(ValueError, match="requires"):
        validate_state(bad)


def test_validate_state_rejects_duplicates_inside_state():
    bad = {
        "schema_version": 1,
        "wave_id": None,
        "entries": [{"backlog_id": "b"}, {"backlog_id": "b"}],
    }
    with pytest.raises(ValueError, match="state.entries"):
        validate_state(bad)


# --------------------------------------------------------------------------
# transitions across waves


def test_transition_advances_pending_to_settled():
    state = next_sync_state(None, [_entry("b1")], wave_id="w")
    state = next_sync_state(state, [_pending()])
    assert state["entries"] == [
        {
            "backlog_id": "b1",
            "graded_job_id": "j1",
            "contract_digest": DIGEST_A,
            "settlement_state": "pending",
        }
    ]
    state = next_sync_state(state, [_settled()])
    assert state["entries"][0]["settlement_state"] == "accepted"
    assert state["counts"] == {"total": 1, "settled": 1}
    assert state["wave_id"] == "w"


def test_transition_is_idempotent_for_repeated_entries():
    entries = [
        _pending("b1", "j1", DIGEST_A),
        _settled("b2", "j2", DIGEST_B),
        _entry("b3"),
    ]
    state = next_sync_state(None, entries, wave_id="w")
    again = next_sync_state(state, entries)
    assert again == state


def test_transition_accepts_new_backlog_items_in_later_waves():
    state = _wave(_settled(), wave_id="w")
    state = next_sync_state(state, [_settled(), _entry("b2")])
    assert [row["backlog_id"] for row in state["entries"]] == ["b1", "b2"]
    assert state["counts"] == {"total": 2, "settled": 1}


def test_transition_does_not_inherit_assignment_for_ambiguous_advance():
    # Re-stating a pending entry without its recorded job id is rejected:
    # the remote Graded job id must be kept once it is present.
    state = _wave(_pending())
    with pytest.raises(ValueError, match="must keep its graded_job_id"):
        next_sync_state(state, [_entry("b1", state="pending")])
    with pytest.raises(ValueError, match="must keep its graded_job_id"):
        next_sync_state(state, [_entry("b1")])


def test_transition_rejects_changed_job_id():
    state = _wave(_pending())
    with pytest.raises(ValueError, match="already mapped to graded_job_id 'j1'"):
        next_sync_state(state, [_pending("b1", "j9", DIGEST_A)])


def test_transition_rejects_changed_digest():
    state = _wave(_pending())
    with pytest.raises(ValueError, match="different contract_digest"):
        next_sync_state(state, [_pending("b1", "j1", DIGEST_B)])


def test_transition_rejects_dropped_digest():
    state = _wave(_pending())
    with pytest.raises(ValueError, match="must keep its contract_digest"):
        next_sync_state(state, [_entry("b1", job="j1", state="pending")])


def test_transition_rejects_dropped_backlog():
    state = _wave(_entry("b1"), _entry("b2"), wave_id="w")
    with pytest.raises(ValueError, match="must be carried into the next state"):
        next_sync_state(state, [_entry("b1")])


def test_transition_rejects_dropped_settled_backlog():
    state = _wave(_settled())
    with pytest.raises(ValueError, match="must be carried into the next state"):
        next_sync_state(state, [])


def test_transition_accepts_repeated_settled_state():
    state = _wave(_settled())
    assert next_sync_state(state, [_settled()]) == state


@pytest.mark.parametrize("next_state", [REJECTED, WITHDRAWN])
def test_transition_rejects_settled_state_change(next_state):
    state = _wave(_settled())
    with pytest.raises(ValueError, match="cannot change settlement_state"):
        next_sync_state(state, [_settled(state=next_state)])


def test_transition_rejects_falling_back_to_pending():
    state = _wave(_settled(state=REJECTED))
    with pytest.raises(ValueError, match="cannot change settlement_state"):
        next_sync_state(state, [_settled(state=PENDING)])


def test_transition_rejects_wave_id_mismatch():
    state = next_sync_state(None, [], wave_id="wave-1")
    with pytest.raises(ValueError, match="does not match the previous wave_id"):
        next_sync_state(state, [], wave_id="wave-2")


def test_transition_preserves_wave_id_and_rejects_blank():
    state = next_sync_state(None, [], wave_id="wave-1")
    assert next_sync_state(state, [])["wave_id"] == "wave-1"
    assert next_sync_state(state, [], wave_id="wave-1")["wave_id"] == "wave-1"
    with pytest.raises(ValueError, match="wave_id"):
        next_sync_state(state, [], wave_id="  ")


def test_transition_rejects_duplicate_job_id_within_new_entries():
    state = _wave(_pending())
    with pytest.raises(ValueError, match="duplicate graded_job_id 'j1'"):
        next_sync_state(
            state,
            [_pending(), _pending("b2", "j1", DIGEST_B)],
        )


def test_transition_accepts_digest_supplied_later_for_assigned_pending():
    # A pending item submitted without a digest may gain its contract
    # digest later, before any settlement is recorded.
    state = _wave(_entry("b1", job="j1", state="pending"))
    state = next_sync_state(state, [_pending()])
    assert state["entries"][0]["contract_digest"] == DIGEST_A
    state = next_sync_state(state, [_settled()])
    assert state["entries"][0]["settlement_state"] == "accepted"


def test_transition_rejects_digest_change_once_assigned():
    state = _wave(_pending())
    with pytest.raises(ValueError, match="different contract_digest"):
        next_sync_state(state, [_pending("b1", "j1", DIGEST_C)])


def test_transition_rejects_settled_entry_carrying_new_digest():
    state = _wave(_entry("b1", job="j1", state="pending"))
    state = next_sync_state(state, [_settled()])
    with pytest.raises(ValueError, match="different contract_digest"):
        next_sync_state(state, [_settled(digest=DIGEST_B)])


def test_transition_is_json_round_trippable():
    import json

    state = next_sync_state(
        None,
        [_settled("b2", "j2", DIGEST_B, state=WITHDRAWN), _entry("b1")],
        wave_id="w",
    )
    restored = json.loads(json.dumps(state))
    assert restored == state
    # A state decoded from JSON text is accepted as the previous state.
    assert next_sync_state(restored, [row for row in state["entries"]]) == state
    wave_id, entries = validate_state(restored)
    assert wave_id == "w"
    assert len(entries) == 2


# --------------------------------------------------------------------------
# summarize_sync_state


def test_summarize_sync_state_counts_each_state():
    entries = [
        _entry("b1"),
        _entry("b2", job="j2", state="pending"),
        _entry("b3", job="j3", digest=DIGEST_A, state="accepted"),
        _entry("b4", job="j4", digest=DIGEST_B, state="rejected"),
        _entry("b5", state="withdrawn", job="j5", digest=DIGEST_C),
        _entry("b6", job="j6", digest=DIGEST_A, state="accepted"),
    ]
    summary = summarize_sync_state(entries)
    assert summary == {
        "total": 6,
        "settled": 4,
        "pending_no_job": 1,
        "missing_digest": 2,
        "by_state": {"pending": 2, "accepted": 2, "rejected": 1, "withdrawn": 1},
    }
    assert list(summary["by_state"]) == list(SETTLEMENT_STATES)


def test_summarize_sync_state_empty():
    assert summarize_sync_state([]) == {
        "total": 0,
        "settled": 0,
        "pending_no_job": 0,
        "missing_digest": 0,
        "by_state": {"pending": 0, "accepted": 0, "rejected": 0, "withdrawn": 0},
    }


def test_summarize_sync_state_is_order_independent():
    entries = [
        _entry("b1", job="j1", digest=DIGEST_A, state="accepted"),
        _entry("b2"),
        _entry("b3", job="j3", state="pending"),
    ]
    assert summarize_sync_state(entries) == summarize_sync_state(reversed(entries))


def test_summarize_sync_state_validates_and_rejects_duplicates():
    with pytest.raises(ValueError, match="duplicate backlog_id"):
        summarize_sync_state([_entry("b"), _entry("b")])
    with pytest.raises(ValueError, match="requires"):
        summarize_sync_state([{"backlog_id": "b", "settlement_state": "accepted"}])
    with pytest.raises(TypeError):
        summarize_sync_state("not entries")


def test_summarize_sync_state_accepts_generated_state_entries():
    state = next_sync_state(
        None,
        [
            _entry("b1"),
            _entry("b2", job="j2", digest=DIGEST_A, state="accepted"),
            _entry("b3", job="j3", digest=DIGEST_B, state="rejected"),
        ],
    )
    summary = summarize_sync_state(state["entries"])
    assert summary["total"] == state["counts"]["total"] == 3
    assert summary["settled"] == state["counts"]["settled"] == 2
    assert summary["pending_no_job"] == 1


def test_public_constants():
    assert SYNC_STATE_SCHEMA_VERSION == 1
    assert DEFAULT_SETTLEMENT_STATE == PENDING == "pending"
    assert SETTLEMENT_STATES == ("pending", "accepted", "rejected", "withdrawn")
    assert set(SETTLEMENT_STATES) == {PENDING, ACCEPTED, REJECTED, WITHDRAWN}


def test_module_uses_only_std_library():
    import ast
    import sys
    from pathlib import Path

    source = (
        Path(__file__).resolve().parents[1]
        / "src"
        / "subnet_contracts"
        / "arbos_project_sync_state.py"
    )
    tree = ast.parse(source.read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            imported.add(node.module.split(".")[0])
    non_stdlib = {
        name
        for name in imported
        if name not in sys.stdlib_module_names and name != "typing"
    }
    assert non_stdlib == set()
