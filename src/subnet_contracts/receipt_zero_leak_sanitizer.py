"""Zero-leak sanitizer for client-facing receipt exports (stdlib only).

Use this before a Graded receipt leaves a private repo for a public repo or a
client.  :func:`export_receipt_json` removes every forbidden key, serializes the
result canonically, and then re-reads the exported text to assert that no
forbidden key is left anywhere in it.

Key matching
------------
The forbidden names are listed in :data:`FORBIDDEN_KEYS`.  A key is split into
words at separators, digits and camelCase boundaries, ignoring case, Unicode
compatibility forms and invisible format characters.  It is forbidden when any
run of adjacent words spells a forbidden name or its plural, so ``Model``,
``model_id``, ``clientReserve`` and ``margin-curves`` are all removed, while
``remodel`` is kept.

A forbidden key is removed together with its whole value.  String values that
themselves hold JSON are inspected too; one that contains a forbidden key is
replaced by its sanitized canonical encoding.  Other string values are free text
and are not rewritten: only keys are policed.

Maintained by The Ormas team.
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Mapping
from decimal import Decimal
from typing import Any

from .canonical_json import canonical_dumps

__all__ = [
    "FORBIDDEN_KEYS",
    "MAX_DEPTH",
    "ForbiddenKeyLeak",
    "assert_zero_leak",
    "export_receipt_json",
    "find_forbidden_keys",
    "is_forbidden_key",
    "sanitize_receipt",
]

FORBIDDEN_KEYS = frozenset(
    {"model", "provider", "client_reserve", "margin_curve", "estimator"}
)

# Nesting limit across containers and embedded JSON strings combined.
MAX_DEPTH = 64

_SPELLINGS = frozenset(
    name.replace("_", "") + suffix for name in FORBIDDEN_KEYS for suffix in ("", "s")
)
_LONGEST_SPELLING = max(map(len, _SPELLINGS))
_ACRONYM_BOUNDARY = re.compile(r"([A-Z]+)([A-Z][a-z])")
_CAMEL_BOUNDARY = re.compile(r"([a-z0-9])([A-Z])")
_WORD = re.compile(r"[^\W\d_]+|\d+")


class ForbiddenKeyLeak(ValueError):
    """Raised when a forbidden key is present in data meant for a client.

    ``paths`` holds the sorted JSON Pointer of each offending key.  Values are
    never included, so the message does not repeat the leaked data.
    """

    def __init__(self, paths: list[str]) -> None:
        self.paths = tuple(paths)
        super().__init__(f"forbidden keys present at: {', '.join(self.paths)}")


class _Pairs(list):
    """A decoded JSON object that keeps duplicate keys visible."""


def is_forbidden_key(key: str) -> bool:
    """Return True when *key* names one of :data:`FORBIDDEN_KEYS`."""
    if not isinstance(key, str):
        raise TypeError(f"key must be a string, not {type(key).__name__}")
    text = unicodedata.normalize("NFKC", key)
    text = "".join(char for char in text if unicodedata.category(char) != "Cf")
    text = _ACRONYM_BOUNDARY.sub(r"\1 \2", text)
    text = _CAMEL_BOUNDARY.sub(r"\1 \2", text)
    words = _WORD.findall(text.casefold())
    for start in range(len(words)):
        run = ""
        for word in words[start:]:
            run += word
            if run in _SPELLINGS:
                return True
            if len(run) >= _LONGEST_SPELLING:
                break
    return False


def _parse_int(text: str) -> int | Decimal:
    try:
        return int(text)
    except ValueError:  # beyond the interpreter's integer digit limit
        return Decimal(text)


def _decode(text: str) -> Any:
    try:
        return json.loads(text, object_pairs_hook=_Pairs, parse_int=_parse_int)
    except RecursionError:
        raise ValueError("JSON is nested too deeply") from None


def _clean(value: Any, path: str, depth: int, leaks: list[str]) -> Any:
    """Return a sanitized copy of *value*, recording removed keys in *leaks*."""
    if depth > MAX_DEPTH:
        raise ValueError(f"nesting exceeds {MAX_DEPTH} levels (or is circular)")
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return _clean_string(str.__str__(value), path, depth, leaks)
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError(f"{path or '/'}: Decimal must be finite")
        return str(value)
    if isinstance(value, (_Pairs, Mapping)):
        result = {}
        for key, item in value if isinstance(value, _Pairs) else value.items():
            if not isinstance(key, str):
                raise TypeError(f"object keys must be str, not {type(key).__name__}")
            key = str.__str__(key)
            child = f"{path}/{key.replace('~', '~0').replace('/', '~1')}"
            if is_forbidden_key(key):
                leaks.append(child)
            else:
                result[key] = _clean(item, child, depth + 1, leaks)
        return result
    if isinstance(value, (list, tuple)):
        return [
            _clean(item, f"{path}/{index}", depth + 1, leaks)
            for index, item in enumerate(value)
        ]
    raise TypeError(f"{path or '/'}: type {type(value).__name__} is not exportable")


def _clean_string(text: str, path: str, depth: int, leaks: list[str]) -> str:
    # Only objects, arrays and re-encoded strings can carry keys.
    if not text.lstrip().startswith(("{", "[", '"')):
        return text
    try:
        decoded = _decode(text)
    except json.JSONDecodeError:
        return text
    found: list[str] = []
    cleaned = _clean(decoded, path, depth + 1, found)
    if not found:
        return text
    leaks.extend(found)
    return canonical_dumps(cleaned)


def find_forbidden_keys(value: Any) -> list[str]:
    """Return the sorted JSON Pointers of all forbidden keys inside *value*.

    Paths inside an embedded JSON string continue from that string's own path.
    Only the outermost forbidden key of a removed subtree is reported.
    """
    leaks: list[str] = []
    _clean(value, "", 0, leaks)
    return sorted(set(leaks))


def assert_zero_leak(exported_json: str) -> None:
    """Assert that the JSON text *exported_json* holds no forbidden key.

    Duplicate object keys are all inspected, not only the last occurrence.
    Raises :class:`ForbiddenKeyLeak` on a leak, ``TypeError`` for a non-string
    argument and ``ValueError`` for text that is not valid JSON.
    """
    if not isinstance(exported_json, str):
        raise TypeError("exported_json: must be a string")
    paths = find_forbidden_keys(_decode(exported_json))
    if paths:
        raise ForbiddenKeyLeak(paths)


def sanitize_receipt(receipt: Mapping[str, Any]) -> dict[str, Any]:
    """Return a new JSON-ready copy of *receipt* without any forbidden key.

    Mappings become dicts, tuples become lists and finite ``Decimal`` amounts
    become strings.  The input is never mutated.  Raises ``TypeError`` for
    unsupported types or non-string keys and ``ValueError`` for non-finite
    Decimals or excessive nesting.
    """
    if not isinstance(receipt, Mapping):
        raise TypeError("receipt: must be a mapping")
    return _clean(receipt, "", 0, [])


def export_receipt_json(receipt: Mapping[str, Any]) -> str:
    """Sanitize *receipt* and return its verified canonical JSON text.

    Besides the errors of :func:`sanitize_receipt`, raises ``ValueError`` for
    NaN, infinite floats or lone surrogates.
    """
    exported = canonical_dumps(sanitize_receipt(receipt))
    assert_zero_leak(exported)
    return exported
