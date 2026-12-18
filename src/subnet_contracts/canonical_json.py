"""Deterministic canonical JSON serialization in the style of RFC 8785 (stdlib only).

Canonicalization rules:
    - no insignificant whitespace (compact "," and ":" separators)
    - object keys must be strings and are sorted by their UTF-16 code units
    - strings are emitted as UTF-8 text; only '"', '\\' and control characters
      are escaped, using the short forms (\\b \\t \\n \\f \\r) where defined and
      lowercase \\u00xx otherwise; lone surrogates are rejected
    - floats use the ECMAScript Number-to-string format (shortest round-trip
      digits, so 1.0 -> "1", 1e21 -> "1e+21", -0.0 -> "0")
    - ints are emitted exactly as decimal integers
    - NaN and +/-Infinity are rejected
    - only dict, list, tuple, str, int, float, bool and None are accepted
"""

import hashlib
import json
import math


def _format_float(value: float) -> str:
    if math.isnan(value) or math.isinf(value):
        raise ValueError(f"non-finite float is not allowed in canonical JSON: {value!r}")
    if value == 0:
        return "0"
    sign = "-" if value < 0 else ""
    mantissa, _, exp = repr(abs(value)).partition("e")
    int_part, _, frac_part = mantissa.partition(".")
    digits = int_part + frac_part
    # Decimal point position relative to the start of ``digits``.
    point = len(int_part) + int(exp or 0)
    stripped = digits.lstrip("0")
    point -= len(digits) - len(stripped)
    digits = stripped.rstrip("0")
    k, n = len(digits), point
    if k <= n <= 21:
        text = digits + "0" * (n - k)
    elif 0 < n <= 21:
        text = digits[:n] + "." + digits[n:]
    elif -6 < n <= 0:
        text = "0." + "0" * -n + digits
    else:
        e = n - 1
        exponent = ("+" if e > 0 else "-") + str(abs(e))
        head = digits if k == 1 else digits[0] + "." + digits[1:]
        text = head + "e" + exponent
    return sign + text


def _format_string(value: str) -> str:
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ValueError("string contains a lone surrogate") from exc
    return json.dumps(value, ensure_ascii=False)


def _utf16_key(key: str) -> bytes:
    return key.encode("utf-16-be", "surrogatepass")


def _serialize(obj, parts: list, active: set) -> None:
    if obj is None:
        parts.append("null")
    elif obj is True:
        parts.append("true")
    elif obj is False:
        parts.append("false")
    elif isinstance(obj, str):
        parts.append(_format_string(obj))
    elif isinstance(obj, int):
        parts.append(int.__repr__(obj))
    elif isinstance(obj, float):
        parts.append(_format_float(obj))
    elif isinstance(obj, (dict, list, tuple)):
        if id(obj) in active:
            raise ValueError("circular reference detected")
        active.add(id(obj))
        if isinstance(obj, dict):
            for key in obj:
                if not isinstance(key, str):
                    raise TypeError(f"object keys must be str, not {type(key).__name__}")
            parts.append("{")
            for i, key in enumerate(sorted(obj, key=_utf16_key)):
                if i:
                    parts.append(",")
                parts.append(_format_string(key))
                parts.append(":")
                _serialize(obj[key], parts, active)
            parts.append("}")
        else:
            parts.append("[")
            for i, item in enumerate(obj):
                if i:
                    parts.append(",")
                _serialize(item, parts, active)
            parts.append("]")
        active.discard(id(obj))
    else:
        raise TypeError(f"type {type(obj).__name__} is not JSON serializable")


def canonical_dumps(obj) -> str:
    """Serialize ``obj`` to its canonical JSON text.

    Raises ValueError for NaN/Infinity, lone surrogates and circular
    references, and TypeError for unsupported types or non-str object keys.
    """
    parts = []
    _serialize(obj, parts, set())
    return "".join(parts)


def canonical_sha256(obj) -> str:
    """Return the hex SHA-256 digest of the UTF-8 encoded canonical JSON of ``obj``."""
    return hashlib.sha256(canonical_dumps(obj).encode("utf-8")).hexdigest()


def canonical_equal(a, b) -> bool:
    """Return True when ``a`` and ``b`` have identical canonical JSON forms.

    Errors from serializing either value propagate unchanged.
    """
    return canonical_dumps(a) == canonical_dumps(b)
