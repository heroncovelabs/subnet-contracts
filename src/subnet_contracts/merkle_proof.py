"""Binary Merkle tree with domain-separated SHA-256 hashing (stdlib only).

Hashing rules:
    leaf hash = SHA-256(0x00 || leaf_bytes)
    node hash = SHA-256(0x01 || left_hash || right_hash)

When a level has an odd number of nodes, the last node is promoted to the
next level unchanged (no duplication), so no proof entry is produced for it.
"""

import hashlib
import hmac

LEAF_PREFIX = b"\x00"
NODE_PREFIX = b"\x01"


def _leaf_hash(leaf: bytes) -> bytes:
    return hashlib.sha256(LEAF_PREFIX + bytes(leaf)).digest()


def _node_hash(left: bytes, right: bytes) -> bytes:
    return hashlib.sha256(NODE_PREFIX + left + right).digest()


def build_merkle_tree(leaves_bytes) -> dict:
    """Build a Merkle tree from a non-empty sequence of byte strings.

    Returns a dict with:
        "leaf_count": number of leaves
        "levels": list of levels, each a list of hex digests;
                  levels[0] are leaf hashes, levels[-1] is the root level
        "root": hex root digest
    """
    leaves = list(leaves_bytes)
    if not leaves:
        raise ValueError("cannot build a Merkle tree from zero leaves")
    level = [_leaf_hash(leaf) for leaf in leaves]
    levels = [[h.hex() for h in level]]
    while len(level) > 1:
        nxt = []
        for i in range(0, len(level) - 1, 2):
            nxt.append(_node_hash(level[i], level[i + 1]))
        if len(level) % 2 == 1:
            nxt.append(level[-1])
        level = nxt
        levels.append([h.hex() for h in level])
    return {
        "leaf_count": len(leaves),
        "levels": levels,
        "root": level[0].hex(),
    }


def generate_merkle_proof(tree: dict, index: int) -> list:
    """Return the inclusion proof for the leaf at ``index``.

    Each element is a dict {"hash": hex_sibling, "position": "left"|"right"},
    where "position" states which side the sibling sits on.
    """
    levels = tree["levels"]
    if isinstance(index, bool) or not isinstance(index, int):
        raise TypeError("index must be an int")
    if not 0 <= index < len(levels[0]):
        raise IndexError("leaf index out of range")
    proof = []
    idx = index
    for level in levels[:-1]:
        if idx % 2 == 1:
            proof.append({"hash": level[idx - 1], "position": "left"})
        elif idx + 1 < len(level):
            proof.append({"hash": level[idx + 1], "position": "right"})
        idx //= 2
    return proof


def verify_merkle_proof(leaf_bytes, proof, root_hex) -> bool:
    """Check that ``leaf_bytes`` is included under ``root_hex`` via ``proof``."""
    try:
        h = _leaf_hash(leaf_bytes)
        for step in proof:
            sibling = bytes.fromhex(step["hash"])
            position = step["position"]
            if position == "left":
                h = _node_hash(sibling, h)
            elif position == "right":
                h = _node_hash(h, sibling)
            else:
                return False
        return hmac.compare_digest(h.hex(), str(root_hex).lower())
    except (TypeError, ValueError, KeyError, AttributeError):
        return False
