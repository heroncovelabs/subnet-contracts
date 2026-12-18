import hashlib

import pytest

from subnet_contracts.merkle_proof import (
    build_merkle_tree,
    generate_merkle_proof,
    verify_merkle_proof,
)

LEAVES = [b"a", b"b", b"c", b"d", b"e"]


def _leaf(x):
    return hashlib.sha256(b"\x00" + x).digest()


def _node(l, r):
    return hashlib.sha256(b"\x01" + l + r).digest()


def test_deterministic_root():
    t1 = build_merkle_tree(LEAVES)
    t2 = build_merkle_tree(list(LEAVES))
    assert t1 == t2
    assert t1["leaf_count"] == 5


def test_two_leaf_root_matches_manual_hash():
    tree = build_merkle_tree([b"x", b"y"])
    expected = _node(_leaf(b"x"), _leaf(b"y")).hex()
    assert tree["root"] == expected


def test_domain_separation_leaf_vs_node():
    # A leaf equal to the concatenated child hashes must not collide with the node.
    tree = build_merkle_tree([b"x", b"y"])
    fake_leaf = _leaf(b"x") + _leaf(b"y")
    assert build_merkle_tree([fake_leaf])["root"] != tree["root"]


def test_single_leaf_tree():
    tree = build_merkle_tree([b"only"])
    assert tree["root"] == _leaf(b"only").hex()
    assert generate_merkle_proof(tree, 0) == []
    assert verify_merkle_proof(b"only", [], tree["root"]) is True


def test_empty_input_rejected():
    with pytest.raises(ValueError):
        build_merkle_tree([])


@pytest.mark.parametrize("n", [1, 2, 3, 4, 5, 7, 8, 16, 17])
def test_all_proofs_verify(n):
    leaves = [f"leaf-{i}".encode() for i in range(n)]
    tree = build_merkle_tree(leaves)
    for i, leaf in enumerate(leaves):
        proof = generate_merkle_proof(tree, i)
        assert verify_merkle_proof(leaf, proof, tree["root"]) is True


def test_proof_structure():
    tree = build_merkle_tree(LEAVES)
    proof = generate_merkle_proof(tree, 0)
    assert all(set(step) == {"hash", "position"} for step in proof)
    assert all(step["position"] in ("left", "right") for step in proof)
    assert proof[0] == {"hash": _leaf(b"b").hex(), "position": "right"}


def test_wrong_leaf_rejected():
    tree = build_merkle_tree(LEAVES)
    proof = generate_merkle_proof(tree, 2)
    assert verify_merkle_proof(b"not-c", proof, tree["root"]) is False


def test_wrong_proof_rejected():
    tree = build_merkle_tree(LEAVES)
    proof = generate_merkle_proof(tree, 2)
    assert verify_merkle_proof(b"c", proof[:-1], tree["root"]) is False
    assert verify_merkle_proof(b"c", generate_merkle_proof(tree, 1), tree["root"]) is False


def test_wrong_root_rejected():
    tree = build_merkle_tree(LEAVES)
    other = build_merkle_tree([b"zzz"])
    proof = generate_merkle_proof(tree, 3)
    assert verify_merkle_proof(b"d", proof, other["root"]) is False


def test_flipped_position_rejected():
    tree = build_merkle_tree(LEAVES)
    proof = generate_merkle_proof(tree, 0)
    flipped = [
        {"hash": proof[0]["hash"], "position": "left" if proof[0]["position"] == "right" else "right"}
    ] + proof[1:]
    assert verify_merkle_proof(b"a", flipped, tree["root"]) is False


def test_malformed_inputs_return_false():
    tree = build_merkle_tree(LEAVES)
    proof = generate_merkle_proof(tree, 0)
    assert verify_merkle_proof(b"a", [{"hash": "zz", "position": "right"}], tree["root"]) is False
    assert verify_merkle_proof(b"a", [{"hash": proof[0]["hash"], "position": "up"}], tree["root"]) is False
    assert verify_merkle_proof(b"a", proof, "not-hex") is False


def test_root_hex_case_insensitive():
    tree = build_merkle_tree(LEAVES)
    proof = generate_merkle_proof(tree, 4)
    assert verify_merkle_proof(b"e", proof, tree["root"].upper()) is True


def test_generate_index_out_of_range():
    tree = build_merkle_tree(LEAVES)
    with pytest.raises(IndexError):
        generate_merkle_proof(tree, 5)
    with pytest.raises(IndexError):
        generate_merkle_proof(tree, -1)


def test_generate_index_type_checked():
    tree = build_merkle_tree(LEAVES)
    with pytest.raises(TypeError):
        generate_merkle_proof(tree, "0")
