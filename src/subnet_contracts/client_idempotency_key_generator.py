"""Deterministic client idempotency keys derived from the submission identity.

The public entry points are :func:`generate_idempotency_key`,
:func:`parse_idempotency_key` and :func:`is_idempotency_key`.

A client idempotency key lets a submission endpoint recognise retries of the
same request and reject duplicate side effects.  The key is derived from the
submission identity only:

``tenant_id``
    The tenant the client submits on behalf of: a stable, non-empty string
    such as an account or organisation identifier.
``contract_digest``
    The content digest of the contract payload being submitted.  A 64-hex
    SHA-256 digest is accepted in lowercase or uppercase and normalised to
    lowercase; any other non-empty text is accepted verbatim.
``action_type``
    What the client is doing with the contract: a non-empty string such as
    ``"submit"`` or ``"revoke"``.

Key format
----------
Keys are returned as 64 lowercase hexadecimal characters (a full SHA-256
digest, so collisions are negligible).  They are computed as::

    SHA-256(
        b"subnet.client-idempotency-key.v1"
        b"\\x00" + tenant_id
        b"\\x00" + canonical_contract_digest
        b"\\x00" + action_type
    )

The domain-separation label and the ``NUL`` field separators make the field
boundaries unambiguous: moving text from one field into an adjacent field
always changes the key.  ``canonical_contract_digest`` is the lowercase form
of ``contract_digest`` when it is a 64-hex SHA-256 digest and the exact text
otherwise.

Normalisation
-------------
Each field is trimmed of surrounding whitespace, and every internal run of
whitespace is collapsed to a single space, so ``"  tenant   one "`` and
``"tenant one"`` produce the same key.  Text is NFC-normalised (Unicode
canonical composition), so canonically equivalent spellings of the same name
also produce the same key.  Normalisation never changes the case of a field,
so ``"Acme"`` and ``"acme"`` remain distinct tenants.

The digest is normalised independently of the other fields: a 64-hex value is
lowercased in full, and any other value is whitespace-normalised and kept as
is (including its case).

Determinism and safety
----------------------
The function is pure: it reads no clock, environment, randomness or network,
never mutates its inputs, and repeated calls with equivalent inputs return
identical keys.  Only the Python standard library is used.

Errors
------
* Non-string fields raise :class:`TypeError`.
* An empty field (after trimming) raises :class:`ValueError`.
* A digest shorter than :data:`MIN_CONTRACT_DIGEST_LENGTH` characters raises
  :class:`ValueError`, which catches truncated or placeholder digests while
  still accepting short synthetic values in tests.
* Text containing a lone surrogate raises :class:`ValueError`.
* :func:`parse_idempotency_key` rejects anything that is not exactly 64
  lowercase hexadecimal characters and raises :class:`ValueError` otherwise.

The module is informational plumbing for duplicate-submission prevention.  It
makes no claim about the contents of the contract or the tenant and is not a
substitute for server-side idempotency storage.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from typing import Any

__all__ = [
    "KEY_LENGTH",
    "KEY_SCHEME",
    "MIN_CONTRACT_DIGEST_LENGTH",
    "generate_idempotency_key",
    "is_idempotency_key",
    "parse_idempotency_key",
]

KEY_SCHEME = "subnet.client-idempotency-key.v1"
"""Domain-separation label mixed into every key."""

MIN_CONTRACT_DIGEST_LENGTH = 8
"""Shortest accepted ``contract_digest``, in characters."""

KEY_LENGTH = 64
"""Length of a generated key, in lowercase hexadecimal characters."""

_DOMAIN = KEY_SCHEME.encode("utf-8")
_SEPARATOR = b"\x00"
_WHITESPACE = re.compile(r"\s+")
_SHA256_HEX = re.compile(r"[0-9a-fA-F]{64}")


def _normalize_text(value: Any, field: str) -> str:
    """Return ``value`` trimmed, NFC-normalised, with whitespace collapsed."""
    if not isinstance(value, str):
        raise TypeError(f"{field} must be a string")
    try:
        value = unicodedata.normalize("NFC", value)
        text = _WHITESPACE.sub(" ", value).strip()
        text.encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError(f"{field} must not contain lone surrogates") from None
    if not text:
        raise ValueError(f"{field} must be a non-empty string")
    return text


def _normalize_digest(value: Any) -> str:
    """Return the canonical spelling of ``contract_digest``."""
    if not isinstance(value, str):
        raise TypeError("contract_digest must be a string")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError("contract_digest must not contain lone surrogates") from None
    text = value.strip()
    if not text:
        raise ValueError("contract_digest must be a non-empty string")
    if _SHA256_HEX.fullmatch(text):
        return text.lower()
    text = _normalize_text(text, "contract_digest")
    if len(text) < MIN_CONTRACT_DIGEST_LENGTH:
        raise ValueError(
            "contract_digest must be at least "
            f"{MIN_CONTRACT_DIGEST_LENGTH} characters long"
        )
    return text


def generate_idempotency_key(
    tenant_id: str,
    contract_digest: str,
    action_type: str,
) -> str:
    """Return the deterministic idempotency key for one submission identity.

    ``tenant_id`` and ``action_type`` are trimmed, NFC-normalised and have
    internal whitespace collapsed; ``contract_digest`` is lowercased when it
    is a 64-hex SHA-256 digest.  The result is 64 lowercase hexadecimal
    characters and depends only on the three normalised fields.

    Raises :class:`TypeError` when a field is not a string and
    :class:`ValueError` when a field is empty, when ``contract_digest`` is
    shorter than :data:`MIN_CONTRACT_DIGEST_LENGTH` characters, or when any
    field contains a lone surrogate.
    """
    tenant = _normalize_text(tenant_id, "tenant_id")
    action = _normalize_text(action_type, "action_type")
    digest = _normalize_digest(contract_digest)

    hasher = hashlib.sha256()
    hasher.update(_DOMAIN)
    hasher.update(_SEPARATOR)
    hasher.update(tenant.encode("utf-8"))
    hasher.update(_SEPARATOR)
    hasher.update(digest.encode("utf-8"))
    hasher.update(_SEPARATOR)
    hasher.update(action.encode("utf-8"))
    return hasher.hexdigest()


def is_idempotency_key(value: Any) -> bool:
    """Return ``True`` when ``value`` has the shape of a generated key.

    A key is a string of exactly :data:`KEY_LENGTH` lowercase hexadecimal
    characters.  Non-strings and uppercase or otherwise malformed text return
    ``False`` instead of raising.
    """
    if not isinstance(value, str) or len(value) != KEY_LENGTH:
        return False
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return all(char in "0123456789abcdef" for char in value)


def parse_idempotency_key(value: Any) -> str:
    """Validate ``value`` as a key and return it unchanged.

    ``value`` must be a string of exactly 64 lowercase hexadecimal
    characters.  Anything else raises :class:`ValueError`.
    """
    if not is_idempotency_key(value):
        raise ValueError(
            "idempotency key must be "
            f"{KEY_LENGTH} lowercase hexadecimal characters"
        )
    return value
