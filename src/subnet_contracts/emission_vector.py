"""Validation and diffing of u16 emission weight vectors (pure stdlib).

A vector is either a mapping ``{recipient_key: weight_u16}`` or a sequence of
weights (recipients are then identified by their index).

Weights must be ints in the exact u16 range [0, 65535] (bools are rejected)
and, for validation, must sum exactly to ``expected_sum``.

Basis points (bps) are integer shares of the vector total:
``bps = weight * 10000 // total`` (floor), and deltas are ``after_bps - before_bps``.
"""

from collections.abc import Mapping, Sequence

U16_MIN = 0
U16_MAX = 65535
BPS_SCALE = 10000


def _is_u16(value):
    return isinstance(value, int) and not isinstance(value, bool) and U16_MIN <= value <= U16_MAX


def _canonical_keys(keys):
    """Return keys in a deterministic order (natural order, str fallback)."""
    keys = list(keys)
    try:
        return sorted(keys)
    except TypeError:
        return sorted(keys, key=lambda k: (type(k).__name__, str(k)))


def _as_mapping(vector):
    """Normalise a mapping or sequence into a dict keyed by recipient."""
    if isinstance(vector, Mapping):
        return dict(vector)
    if isinstance(vector, (str, bytes)) or not isinstance(vector, Sequence):
        raise TypeError("emission vector must be a mapping or a sequence")
    return {index: weight for index, weight in enumerate(vector)}


def validate_emission_weights(weights_u16, *, expected_sum=65535):
    """Validate an emission vector.

    Returns a dict:
      ``valid``: True when there are no errors
      ``errors``: list of human-readable error strings
      ``sum``: exact integer sum of the valid-typed weights
      ``expected_sum``: the sum that was required
      ``entries``: list of ``(key, weight)`` in canonical order
    """
    weights = _as_mapping(weights_u16)
    errors = []
    entries = []
    total = 0
    for key in _canonical_keys(weights.keys()):
        weight = weights[key]
        entries.append((key, weight))
        if not _is_u16(weight):
            errors.append(
                f"weight for {key!r} out of u16 range [{U16_MIN}, {U16_MAX}] or not an int: {weight!r}"
            )
            continue
        total += weight
    if total != expected_sum:
        errors.append(f"sum {total} != expected {expected_sum}")
    return {
        "valid": not errors,
        "errors": errors,
        "sum": total,
        "expected_sum": expected_sum,
        "entries": entries,
    }


def _bps_shares(weights):
    total = sum(weights.values())
    if total == 0:
        return {key: 0 for key in weights}
    return {key: w * BPS_SCALE // total for key, w in weights.items()}


def diff_emission_vectors(before_u16, after_u16):
    """Diff two emission vectors per recipient key.

    Both vectors must be valid u16 vectors (sum is not required to match
    between them, so shares are computed against each vector's own total).
    Raises ValueError if any weight is outside the u16 range or not an int.

    Returns a dict:
      ``changes``: list of dicts in canonical key order with keys
        ``key``, ``before``, ``after``, ``before_bps``, ``after_bps``, ``delta_bps``
        (only keys whose weight or bps share changed are included)
      ``before_sum``, ``after_sum``: totals of each vector
      ``unchanged``: True when no change is present
    """
    before = _as_mapping(before_u16)
    after = _as_mapping(after_u16)
    for name, vec in (("before", before), ("after", after)):
        for key in _canonical_keys(vec.keys()):
            if not _is_u16(vec[key]):
                raise ValueError(f"{name} weight for {key!r} is not a u16 int: {vec[key]!r}")

    before_bps = _bps_shares(before)
    after_bps = _bps_shares(after)
    changes = []
    for key in _canonical_keys(set(before) | set(after)):
        b_w = before.get(key, 0)
        a_w = after.get(key, 0)
        b_b = before_bps.get(key, 0)
        a_b = after_bps.get(key, 0)
        if b_w == a_w and b_b == a_b:
            continue
        changes.append({
            "key": key,
            "before": b_w,
            "after": a_w,
            "before_bps": b_b,
            "after_bps": a_b,
            "delta_bps": a_b - b_b,
        })
    return {
        "changes": changes,
        "before_sum": sum(before.values()),
        "after_sum": sum(after.values()),
        "unchanged": not changes,
    }
