"""Bot Bridge HTTP header and bearer-token format validator.

The Bot Bridge forwards a caller-supplied HTTP header mapping to the
public repo service or to the private repo service.  Each surface expects a
different key prefix, and an admin token must never be accepted by either
repo surface.  This module validates the *format* of an ``Authorization``
header (plus a few well-known companion headers) without any I/O, clock
access or randomness, so the same input always yields the same report.

What is checked
---------------
``check_auth_header(headers, expected_scope=...)`` inspects a mapping of
HTTP header names to values.  Header names are matched case-insensitively;
a name that occurs twice with different casing is rejected as a duplicate.

The ``Authorization`` value must have the form::

    Bearer <token>

``Bearer`` is matched case-insensitively and is separated from the token by
exactly one space.  Every other scheme (``Basic``, ``Token``, ...) is
``unsupported_scheme``.  The token must be a Bot Bridge key::

    <prefix>.<key_id>.<secret>

* The prefix is a scope: ``bsk`` for the public repo and ``bpk`` for the
  private repo (see ``SCOPE_PREFIXES``).  Any prefix that is not one of
  those known scopes is ``unknown_key_prefix``.  When ``expected_scope`` is
  supplied, a known prefix for another scope is ``wrong_key_prefix``
  instead; an unknown prefix stays ``unknown_key_prefix``.
* ``key_id`` is 8 to 32 lowercase hex characters.  ``secret`` is 32 to 128
  characters from the URL-safe base64 alphabet ``A-Z a-z 0-9 - _``.  A token
  that does not have this shape is ``malformed_token``.

Admin tokens
------------
An admin token is rejected with ``admin_token_rejected`` wherever it turns
up.  The rule is structural rather than a search for words inside a key:

* the token starts with the admin prefix ``adm`` or names an admin scope
  (``admin``, ``adm``, ``administrator``) in any casing, including the
  ``adm_``, ``admin_``, ``admin-`` and ``admin:`` families and bare
  ``admin``-style credentials;
* the first dot-separated segment is the admin prefix or an admin scope
  name, so ``adm.<key_id>.<secret>`` is caught as well;
* the ``key_id`` segment starts with the admin prefix (``bsk.adm...``);
* the ``Authorization`` scheme itself is ``Admin``.

There is no scope, including ``expected_scope=None``, under which an admin
token is accepted: the Bot Bridge never forwards admin credentials to either
repo.

Companion headers
-----------------
Companion headers are checked only when they are present.

* ``X-Key-Id`` must be the bare ``key_id`` of the token; a different value
  is ``key_id_mismatch``.
* ``X-Bot-Bridge-Admin``, ``X-Bot-Bridge-Public-Repo`` and
  ``X-Bot-Bridge-Private-Repo`` carry a yes/no flag (``1/0``,
  ``true/false``, ``yes/no``, ``on/off``, any casing).  Anything else is
  ``malformed_header_value``.  A true ``X-Bot-Bridge-Admin`` flag is
  ``admin_header_present`` even when the token itself is valid.
* A header name or value containing CR, LF, NUL or another control
  character is ``malformed_header`` (header injection).

Security
--------
Findings never echo header values, token material or key ids: each finding
is a stable code plus a fixed message from ``REASON_MESSAGES``.  Reports are
safe to log and to return in an HTTP response body.

Errors
------
Only invalid *arguments* raise.  A non-mapping ``headers``, a non-string
header name or value, or a non-string ``expected_scope`` raises
:class:`TypeError`; an empty header name or an ``expected_scope`` that is not
a known scope name raises :class:`ValueError`.  Anything wrong with the
header *content* is reported as a finding instead of raising.

This validator backs the Graded profile for the public repo and the
private repo.  Sign-off: The Ormas team.
"""
from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Literal

__all__ = [
    "ADMIN_SCOPE_SEGMENTS",
    "AUTH_HEADER_NAMES",
    "AUTHORIZATION_HEADER",
    "FLAG_HEADERS",
    "KEY_ID_HEADER",
    "KEY_ID_MAX_LENGTH",
    "KEY_ID_MIN_LENGTH",
    "REASON_MESSAGES",
    "REASON_ORDER",
    "SCOPES",
    "SCOPE_ADMIN",
    "SCOPE_PREFIXES",
    "SCOPE_PRIVATE_REPO",
    "SCOPE_PUBLIC_REPO",
    "SCHEME",
    "SECRET_MAX_LENGTH",
    "SECRET_MIN_LENGTH",
    "TOKEN_PART_SEPARATOR",
    "TRUTHY_FLAGS",
    "AuthorityHeaderCheck",
    "check_auth_header",
]

#: Header names this validator reads (lowercase) and their companions.
AUTHORIZATION_HEADER = "authorization"
KEY_ID_HEADER = "x-key-id"
ADMIN_FLAG_HEADER = "x-bot-bridge-admin"
REPO_FLAG_HEADERS = ("x-bot-bridge-public-repo", "x-bot-bridge-private-repo")

AUTH_HEADER_NAMES = (AUTHORIZATION_HEADER, KEY_ID_HEADER, ADMIN_FLAG_HEADER, *REPO_FLAG_HEADERS)

#: Companion headers whose value must be a yes/no flag when present.
FLAG_HEADERS = (ADMIN_FLAG_HEADER, *REPO_FLAG_HEADERS)

#: The two repo scopes a caller can expect, plus the admin prefix that is
#: recognised only so it can be rejected.
SCOPE_PUBLIC_REPO = "public_repo"
SCOPE_PRIVATE_REPO = "private_repo"
SCOPE_ADMIN = "admin"
SCOPES = (SCOPE_PUBLIC_REPO, SCOPE_PRIVATE_REPO)

#: Key prefix that leads every Bot Bridge token for each scope.  The admin
#: prefix is known but never acceptable to the Bot Bridge.
SCOPE_PREFIXES: dict[str, str] = {
    SCOPE_PUBLIC_REPO: "bsk",
    SCOPE_PRIVATE_REPO: "bpk",
    SCOPE_ADMIN: "adm",
}

#: Token segments that name an admin scope even when the first segment is
#: not a known scope prefix.
ADMIN_SCOPE_SEGMENTS = frozenset({"admin", "adm", "administrator"})

#: Token scopes ``expected_scope`` will accept.
ALLOWED_SCOPES: dict[str | None, frozenset[str]] = {
    None: frozenset(SCOPES),
    SCOPE_PUBLIC_REPO: frozenset({SCOPE_PUBLIC_REPO}),
    SCOPE_PRIVATE_REPO: frozenset({SCOPE_PRIVATE_REPO}),
}

#: ``Bearer`` scheme followed by one space and the token, then the
#: dot-separated prefix, key id and secret segments.
SCHEME = "Bearer"
SCHEME_SEPARATOR = " "
TOKEN_PART_SEPARATOR = "."
ADMIN_SCHEME = "admin"

KEY_ID_MIN_LENGTH = 8
KEY_ID_MAX_LENGTH = 32
SECRET_MIN_LENGTH = 32
SECRET_MAX_LENGTH = 128
MAX_AUTHORIZATION_LENGTH = 1024

KEY_ID_PATTERN = re.compile(r"[0-9a-f]{%d,%d}" % (KEY_ID_MIN_LENGTH, KEY_ID_MAX_LENGTH))
SECRET_PATTERN = re.compile(r"[A-Za-z0-9_-]{%d,%d}" % (SECRET_MIN_LENGTH, SECRET_MAX_LENGTH))
ADMIN_PREFIX_PATTERN = re.compile(r"(?:adm|admin)[_\-:]")

_FALSE_FLAGS = frozenset({"0", "false", "no", "off"})
TRUTHY_FLAGS = frozenset({"1", "true", "yes", "on"})

# All C0 controls, DEL, the C1 controls and the Unicode line/paragraph
# separators are refused in header names and values.
_CONTROL_CHARS = frozenset(
    [chr(code) for code in range(0x20)]
    + [chr(0x7F)]
    + [chr(code) for code in range(0x80, 0xA0)]
    + ["\u2028", "\u2029"]
)

#: The scope values ``expected_scope`` accepts: the public repo and the
#: private repo.  ``"admin"`` is a recognised key prefix, never a scope.
AuthScope = Literal["public_repo", "private_repo"]

# Finding codes, in the fixed order used when a check raises several.
CODE_OK = "ok"
CODE_MISSING_AUTHORIZATION = "missing_authorization"
CODE_MALFORMED_HEADER = "malformed_header"
CODE_DUPLICATE_HEADER = "duplicate_header"
CODE_MALFORMED_HEADER_VALUE = "malformed_header_value"
CODE_ADMIN_HEADER_PRESENT = "admin_header_present"
CODE_UNSUPPORTED_SCHEME = "unsupported_scheme"
CODE_MALFORMED_TOKEN = "malformed_token"
CODE_ADMIN_TOKEN_REJECTED = "admin_token_rejected"
CODE_UNKNOWN_KEY_PREFIX = "unknown_key_prefix"
CODE_WRONG_KEY_PREFIX = "wrong_key_prefix"
CODE_KEY_ID_MISMATCH = "key_id_mismatch"

# Fixed messages: findings never echo header values or token material.
REASON_MESSAGES: dict[str, str] = {
    CODE_OK: "authorization header is valid",
    CODE_MISSING_AUTHORIZATION: "Authorization header is missing",
    CODE_MALFORMED_HEADER: "header name or value contains a control character",
    CODE_DUPLICATE_HEADER: "header name appears more than once",
    CODE_MALFORMED_HEADER_VALUE: "companion header value is not a recognised flag",
    CODE_ADMIN_HEADER_PRESENT: "admin flag header is set to a true value",
    CODE_UNSUPPORTED_SCHEME: "Authorization scheme must be Bearer",
    CODE_MALFORMED_TOKEN: "bearer token is not a well-formed Bot Bridge key",
    CODE_ADMIN_TOKEN_REJECTED: "admin credentials are not accepted by the Bot Bridge",
    CODE_UNKNOWN_KEY_PREFIX: "token prefix is not a Bot Bridge key prefix",
    CODE_WRONG_KEY_PREFIX: "token prefix does not match the expected scope",
    CODE_KEY_ID_MISMATCH: "X-Key-Id header does not match the token key id",
}

REASON_ORDER: tuple[str, ...] = tuple(REASON_MESSAGES)


@dataclass(frozen=True)
class AuthorityHeaderCheck:
    """Deterministic result of validating one Authorization header mapping.

    ``ok`` is true exactly when ``reasons == ("ok",)``.  ``reasons`` holds
    the distinct finding codes in ``REASON_ORDER`` and ``messages`` the
    matching fixed messages from ``REASON_MESSAGES``.  ``scope`` is the scope
    named by the token prefix, or ``None`` when the prefix is unknown or no
    token was parsed.  ``expected_scope`` echoes the requested scope.  Token
    material is never retained.
    """

    ok: bool
    reasons: tuple[str, ...]
    messages: tuple[str, ...]
    scope: str | None
    expected_scope: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serialisable summary of the result."""
        return {
            "ok": self.ok,
            "reasons": list(self.reasons),
            "messages": list(self.messages),
            "scope": self.scope,
            "expected_scope": self.expected_scope,
        }


def _validate_expected_scope(expected_scope: Any) -> str | None:
    if expected_scope is None:
        return None
    if not isinstance(expected_scope, str):
        raise TypeError("expected_scope must be a string or None")
    if expected_scope not in SCOPES:
        raise ValueError(f"expected_scope must be one of {', '.join(SCOPES)}")
    return expected_scope


def _has_control_char(text: str) -> bool:
    return any(char in _CONTROL_CHARS for char in text)


def _normalize_headers(headers: Any) -> tuple[dict[str, str], set[str]]:
    """Lowercase header names; return the mapping and any duplicated names.

    The first occurrence wins.  A later occurrence adds the name to the
    duplicated set unless it carries the identical value, because two
    different values for one name cannot be resolved deterministically.
    """
    if not isinstance(headers, Mapping):
        raise TypeError("headers must be a mapping of header name to value")
    normalized: dict[str, str] = {}
    duplicated: set[str] = set()
    for raw_name, value in headers.items():
        if not isinstance(raw_name, str):
            raise TypeError("header names must be strings")
        if not raw_name:
            raise ValueError("header names must not be empty")
        if not isinstance(value, str):
            raise TypeError("header values must be strings")
        name = raw_name.lower()
        if name in normalized and normalized[name] != value:
            duplicated.add(name)
            continue
        normalized[name] = value
    return normalized, duplicated


def _flag_state(value: str) -> bool | None:
    """Interpret a companion header flag; ``None`` when it is not a flag."""
    text = value.strip().lower()
    if text in TRUTHY_FLAGS:
        return True
    if text in _FALSE_FLAGS:
        return False
    return None


def _looks_like_admin_token(token: str) -> bool:
    """Return True when the bearer token is shaped like an admin credential.

    The check is structural.  A token is admin-shaped when:

    * it starts with the admin prefix ``adm`` or an admin scope name
      (``admin``, ``administrator``) in any casing -- this covers the
      ``adm_``/``admin_``/``admin-``/``admin:`` families, admin-prefixed
      ``adm.<key_id>.<secret>`` keys and bare ``admin`` strings;
    * its first dot-separated segment names an admin scope or starts with
      the admin prefix;
    * its key id segment starts with the admin prefix.

    It never searches the secret segment, so a random secret that happens to
    spell a word is not misclassified; valid keys start with the public repo
    or private repo prefix, never with the admin prefix.
    """
    lowered = token.lower()
    if lowered in ADMIN_SCOPE_SEGMENTS or ADMIN_PREFIX_PATTERN.match(lowered) is not None:
        return True
    head, *rest = lowered.split(TOKEN_PART_SEPARATOR)
    if head in ADMIN_SCOPE_SEGMENTS or head.startswith(SCOPE_PREFIXES[SCOPE_ADMIN]):
        return True
    if rest and rest[0].startswith(SCOPE_PREFIXES[SCOPE_ADMIN]):
        return True
    return False


def _split_bearer(value: str) -> tuple[str, str | None]:
    """Split ``<scheme> <token>``; return the lowercase scheme and token.

    ``token`` is ``None`` when the value is not a ``scheme`` token pair
    separated by exactly one space (missing token, empty token, or a token
    that itself contains whitespace).
    """
    scheme, separator, token = value.partition(SCHEME_SEPARATOR)
    if not separator or not token or any(char.isspace() for char in token):
        return scheme.lower(), None
    return scheme.lower(), token


def _check_token(
    token: str, expected_scope: str | None, add: Callable[[str], None]
) -> str | None:
    """Validate the bearer token; return its recognised scope when known."""
    if _looks_like_admin_token(token):
        add(CODE_ADMIN_TOKEN_REJECTED)

    parts = token.split(TOKEN_PART_SEPARATOR)
    if len(parts) != 3:
        add(CODE_MALFORMED_TOKEN)
        return None

    prefix, key_id, secret = parts
    scope: str | None = None
    if prefix in SCOPE_PREFIXES.values():
        scope = next(name for name, value in SCOPE_PREFIXES.items() if value == prefix)
        if scope not in ALLOWED_SCOPES[expected_scope]:
            add(CODE_WRONG_KEY_PREFIX if expected_scope is not None else CODE_UNKNOWN_KEY_PREFIX)
    else:
        add(CODE_UNKNOWN_KEY_PREFIX)

    if (
        not KEY_ID_PATTERN.fullmatch(key_id)
        or not SECRET_PATTERN.fullmatch(secret)
        or len(token) > MAX_AUTHORIZATION_LENGTH
    ):
        add(CODE_MALFORMED_TOKEN)
    return scope


def check_auth_header(
    headers: Mapping[str, str],
    expected_scope: AuthScope | None = None,
) -> AuthorityHeaderCheck:
    """Validate the ``Authorization`` header in ``headers``.

    ``headers`` maps header names to string values; names are compared
    case-insensitively.  ``expected_scope`` may be ``None`` (accept either
    Bot Bridge repo scope), ``"public_repo"`` or ``"private_repo"``.  Admin
    tokens are rejected for every value of ``expected_scope``: the Bot
    Bridge never forwards admin credentials to either repo.

    Raises TypeError for a non-mapping ``headers``, non-string names or
    values, or a non-string ``expected_scope``; raises ValueError for an
    empty header name or an unknown scope name.
    """
    expected_scope = _validate_expected_scope(expected_scope)
    normalized, duplicated = _normalize_headers(headers)

    found: set[str] = set()

    def add(code: str) -> None:
        found.add(code)

    for name in sorted(duplicated):
        if name in AUTH_HEADER_NAMES:
            add(CODE_DUPLICATE_HEADER)

    # Reject any header (not only the ones this validator reads) that tries
    # to smuggle CR/LF or other control characters into the HTTP message.
    for name, value in normalized.items():
        if _has_control_char(name) or _has_control_char(value):
            add(CODE_MALFORMED_HEADER)

    authorization = normalized.get(AUTHORIZATION_HEADER)
    scope: str | None = None
    token: str | None = None
    if authorization is None:
        add(CODE_MISSING_AUTHORIZATION)
    elif not _has_control_char(authorization):
        value = authorization.strip()
        if len(value) > MAX_AUTHORIZATION_LENGTH:
            add(CODE_MALFORMED_TOKEN)
        scheme, token = _split_bearer(value)
        if scheme == ADMIN_SCHEME:
            add(CODE_ADMIN_TOKEN_REJECTED)
        if scheme != SCHEME.lower():
            add(CODE_UNSUPPORTED_SCHEME)
        elif token is None:
            add(CODE_MALFORMED_TOKEN)
        else:
            scope = _check_token(token, expected_scope, add)

    token_key_id = ""
    if token is not None and token.count(TOKEN_PART_SEPARATOR) == 2:
        token_key_id = token.split(TOKEN_PART_SEPARATOR)[1]

    admin_value = normalized.get(ADMIN_FLAG_HEADER)
    if admin_value is not None and not _has_control_char(admin_value):
        state = _flag_state(admin_value)
        if state is None:
            add(CODE_MALFORMED_HEADER_VALUE)
        elif state:
            add(CODE_ADMIN_HEADER_PRESENT)

    for name in REPO_FLAG_HEADERS:
        flag_value = normalized.get(name)
        if flag_value is not None and not _has_control_char(flag_value):
            if _flag_state(flag_value) is None:
                add(CODE_MALFORMED_HEADER_VALUE)

    key_id_header = normalized.get(KEY_ID_HEADER)
    if key_id_header is not None and not _has_control_char(key_id_header):
        if key_id_header.strip() != token_key_id:
            add(CODE_KEY_ID_MISMATCH)

    reasons = tuple(code for code in REASON_ORDER if code in found)
    if not reasons:
        reasons = (CODE_OK,)
    return AuthorityHeaderCheck(
        ok=reasons == (CODE_OK,),
        reasons=reasons,
        messages=tuple(REASON_MESSAGES[code] for code in reasons),
        scope=scope,
        expected_scope=expected_scope,
    )
