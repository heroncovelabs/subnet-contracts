import pytest

from subnet_contracts.emission_vector import (
    diff_emission_vectors,
    validate_emission_weights,
)


def test_valid_mapping_sums_exactly():
    res = validate_emission_weights({"a": 40000, "b": 25535})
    assert res["valid"] is True
    assert res["errors"] == []
    assert res["sum"] == 65535


def test_valid_sequence_uses_indices():
    res = validate_emission_weights([65535])
    assert res["valid"] is True
    assert res["entries"] == [(0, 65535)]


def test_entries_are_canonically_ordered():
    res = validate_emission_weights({"z": 1, "a": 2, "m": 65532})
    assert [k for k, _ in res["entries"]] == ["a", "m", "z"]


def test_integer_keys_sort_numerically():
    res = validate_emission_weights({10: 1, 2: 65534})
    assert [k for k, _ in res["entries"]] == [2, 10]


def test_sum_mismatch_reported():
    res = validate_emission_weights({"a": 1})
    assert res["valid"] is False
    assert res["sum"] == 1
    assert any("sum 1 != expected 65535" in e for e in res["errors"])


def test_custom_expected_sum():
    assert validate_emission_weights({"a": 3, "b": 4}, expected_sum=7)["valid"] is True
    assert validate_emission_weights({"a": 3, "b": 4}, expected_sum=8)["valid"] is False


@pytest.mark.parametrize("bad", [-1, 65536, 1.0, "5", None, True])
def test_out_of_range_or_wrong_type_rejected(bad):
    res = validate_emission_weights({"a": bad, "b": 65535})
    assert res["valid"] is False
    assert any("'a'" in e for e in res["errors"])


def test_u16_bounds_inclusive():
    assert validate_emission_weights({"a": 0, "b": 65535})["valid"] is True
    assert validate_emission_weights({"a": 65535, "b": 0})["valid"] is True


def test_empty_vector_sum_zero():
    res = validate_emission_weights({})
    assert res["valid"] is False
    assert res["sum"] == 0


def test_non_sequence_input_raises():
    with pytest.raises(TypeError):
        validate_emission_weights("abc")


def test_diff_identical_is_unchanged():
    res = diff_emission_vectors({"a": 65535}, {"a": 65535})
    assert res["unchanged"] is True
    assert res["changes"] == []


def test_diff_basis_point_deltas():
    before = {"a": 32768, "b": 32767}
    after = {"a": 16384, "b": 49151}
    res = diff_emission_vectors(before, after)
    changes = {c["key"]: c for c in res["changes"]}
    assert changes["a"]["before_bps"] == 32768 * 10000 // 65535
    assert changes["a"]["after_bps"] == 16384 * 10000 // 65535
    assert changes["a"]["delta_bps"] == changes["a"]["after_bps"] - changes["a"]["before_bps"]
    assert changes["a"]["delta_bps"] < 0
    assert changes["b"]["delta_bps"] > 0
    assert res["before_sum"] == 65535
    assert res["after_sum"] == 65535


def test_diff_changes_in_canonical_order():
    res = diff_emission_vectors({"c": 1, "a": 1}, {"c": 2, "a": 0, "b": 0})
    # "b" is 0 -> 0 with 0 bps on both sides, so it is not a change.
    assert [c["key"] for c in res["changes"]] == ["a", "c"]


def test_diff_missing_key_treated_as_zero():
    res = diff_emission_vectors({"a": 65535}, {"b": 65535})
    changes = {c["key"]: c for c in res["changes"]}
    assert changes["a"]["after"] == 0
    assert changes["b"]["before"] == 0
    assert changes["a"]["delta_bps"] == -10000
    assert changes["b"]["delta_bps"] == 10000


def test_diff_sequences_supported():
    res = diff_emission_vectors([65535, 0], [0, 65535])
    assert [c["key"] for c in res["changes"]] == [0, 1]


def test_diff_zero_total_vector_has_zero_bps():
    res = diff_emission_vectors({"a": 0}, {"a": 65535})
    c = res["changes"][0]
    assert c["before_bps"] == 0
    assert c["after_bps"] == 10000


def test_diff_rejects_out_of_range():
    with pytest.raises(ValueError):
        diff_emission_vectors({"a": 65536}, {"a": 1})
    with pytest.raises(ValueError):
        diff_emission_vectors({"a": 1}, {"a": -1})
    with pytest.raises(ValueError):
        diff_emission_vectors({"a": True}, {"a": 1})


def test_diff_is_deterministic():
    a = diff_emission_vectors({"x": 10, "y": 20}, {"x": 20, "y": 10, "z": 5})
    b = diff_emission_vectors({"y": 20, "x": 10}, {"z": 5, "y": 10, "x": 20})
    assert a == b
