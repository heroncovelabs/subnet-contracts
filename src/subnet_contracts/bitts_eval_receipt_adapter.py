"""Pair browser-verification check outcomes with settled Graded receipt digests.

The public entry points are :class:`BrowserCheckOutcome`,
:class:`GradedReceipt`, :func:`pair_eval_receipts` and
:func:`render_eval_receipts_json`.

The adapter joins each browser-verification check outcome with the Graded
receipt that records the same evaluation run.  A browser check outcome states
which *check* ran in a *browser* (for example a public repo check or a
private repo check) and whether it *passed*.  A Graded receipt records the
optional SHA-256 *digest* of the Graded evaluation and whether that receipt
has *settled*.  Pairing answers one question: for every browser check
outcome, which Graded receipt digest is paired with it, and has that receipt
settled?

Browser check outcomes
----------------------
Each outcome is either a :class:`BrowserCheckOutcome` or a mapping with
``check_id`` (alias ``id``), ``repo_scope`` (alias ``repo``), ``passed``
(alias ``ok``) and an optional ``browser``.  ``check_id`` must be a non-empty
string that is unique across the batch.  ``repo_scope`` must be one of
:data:`REPO_SCOPES` (``"public repo"`` or ``"private repo"``).  ``passed``
must be a ``bool``.  ``browser``, when supplied, is a non-empty string.

Graded receipts
---------------
Each receipt is either a :class:`GradedReceipt` or a mapping with
``receipt_id`` (alias ``id``), ``check_id``, ``settled`` and an optional
``digest`` (alias ``sha256``).  ``receipt_id`` and ``check_id`` must be
non-empty strings.  ``receipt_id`` must be unique across the batch and
``check_id`` must name a browser check outcome in the same batch.  ``settled``
must be a ``bool``.  ``digest`` is the optional 64-character hexadecimal
SHA-256 of the Graded receipt content: it may be given in upper or lower case
and is normalized to lower case.

Pairing
-------
Pairing is one to one.  Every browser check outcome must have exactly one
Graded receipt and every Graded receipt must name a browser check outcome in
the batch, so the two inputs describe the same set of checks.  A check without
a receipt, a receipt naming an unknown check and a second receipt for the
same check are each rejected with a :class:`ValueError` naming the offending
item.

:func:`pair_eval_receipts` returns a deterministic JSON-compatible mapping::

    {
        "schema_version": "subnet.bitts-eval-receipt-adapter.v1",
        "netuid": 114,
        "pair_count": 2,
        "settled_count": 1,
        "unsettled_count": 1,
        "pairs": [
            {
                "check_id": "public-repo-landing-page",
                "repo_scope": "public repo",
                "browser": "firefox",
                "passed": True,
                "receipt_id": "graded-receipt-0001",
                "settled": True,
                "digest": "<64 lowercase hex>",
            },
            ...
        ],
    }

``pairs`` follows the input order of the browser check outcomes, so the result
depends only on the multiset of outcomes and receipts and never on the order
of either input.  ``settled_count`` counts pairs whose Graded receipt has
settled and ``unsettled_count`` counts the remaining pairs.  Every pair key is
always present; ``browser`` and ``digest`` are ``None`` when they were not
supplied.  The output is informational pairing evidence only: it copies no
free-form metadata and never claims that a check passed or failed beyond what
the caller supplied.

:func:`render_eval_receipts_json` serializes such a report to compact,
deterministic JSON text (keys sorted, no insignificant whitespace) so a
receipt can be committed or compared byte for byte.

Validation
----------
Malformed outcomes or receipts raise :class:`TypeError` (wrong Python type)
or :class:`ValueError` (invalid value, missing or unexpected field, duplicate
identifier, unknown check, unpaired check) naming the offending item, for
example ``outcomes[0].repo_scope``.  Field aliases are resolved before a value
is validated, so errors always use the canonical field name.  Inputs are never
mutated and no I/O, network access, randomness or wall-clock read takes place.
The module uses only the Python standard library.
"""
from __future__ import annotations

import json
import math
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

__all__ = [
    "DEFAULT_NETUID",
    "EVAL_RECEIPT_SCHEMA_VERSION",
    "REPO_SCOPES",
    "BrowserCheckOutcome",
    "GradedReceipt",
    "pair_eval_receipts",
    "render_eval_receipts_json",
]

EVAL_RECEIPT_SCHEMA_VERSION = "subnet.bitts-eval-receipt-adapter.v1"

#: Subnet the adapter is written for (Bitts / SN114).
DEFAULT_NETUID = 114

#: Repository scopes a browser check may describe.
REPO_SCOPES = ("public repo", "private repo")

_DIGEST_RE = re.compile(r"[0-9a-f]{64}")
_SCOPE_ERROR = f"must be one of {REPO_SCOPES[0]!r} or {REPO_SCOPES[1]!r}"

_OUTCOME_ALIASES: dict[str, tuple[str, ...]] = {
    "check_id": ("check_id", "id"),
    "repo_scope": ("repo_scope", "repo"),
    "passed": ("passed", "ok"),
    "browser": ("browser",),
}
_OUTCOME_FIELDS = frozenset(alias for aliases in _OUTCOME_ALIASES.values() for alias in aliases)

_RECEIPT_ALIASES: dict[str, tuple[str, ...]] = {
    "receipt_id": ("receipt_id", "id"),
    "check_id": ("check_id",),
    "settled": ("settled",),
    "digest": ("digest", "sha256"),
}
_RECEIPT_FIELDS = frozenset(alias for aliases in _RECEIPT_ALIASES.values() for alias in aliases)


@dataclass(frozen=True)
class BrowserCheckOutcome:
    """One browser-verification check result.

    ``repo_scope`` is one of :data:`REPO_SCOPES`, ``passed`` is whether the
    browser check passed and ``browser`` optionally names the browser that
    produced the outcome.
    """

    check_id: str
    repo_scope: str
    passed: bool
    browser: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "check_id": self.check_id,
            "repo_scope": self.repo_scope,
            "passed": self.passed,
            "browser": self.browser,
        }


@dataclass(frozen=True)
class GradedReceipt:
    """One Graded receipt for a browser check.

    ``settled`` records whether the Graded receipt has settled and ``digest``
    is the optional 64-character hexadecimal SHA-256 of the receipt content.
    """

    receipt_id: str
    check_id: str
    settled: bool
    digest: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "receipt_id": self.receipt_id,
            "check_id": self.check_id,
            "settled": self.settled,
            "digest": self.digest,
        }


def _require_text(value: Any, field: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{field}: must be a string")
    text = value.strip()
    if not text:
        raise ValueError(f"{field}: must be non-empty")
    return text


def _require_bool(value: Any, field: str) -> bool:
    if not isinstance(value, bool):
        raise TypeError(f"{field}: must be a bool")
    return value


def _optional_text(value: Any, field: str) -> str | None:
    if value is None:
        return None
    return _require_text(value, field)


def _normalize_digest(value: Any, field: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError(f"{field}: must be a string or None")
    digest = value.strip().lower()
    if _DIGEST_RE.fullmatch(digest) is None:
        raise ValueError(f"{field}: must be a 64-character hex digest")
    return digest


def _canonical_fields(
    mapping: Mapping[str, Any],
    aliases: Mapping[str, tuple[str, ...]],
    allowed: frozenset[str],
    label: str,
) -> dict[str, Any]:
    """Resolve alias keys to canonical names in a single pass over *mapping*.

    Rejects unexpected keys and two aliases of the same canonical field with
    :class:`ValueError`.  An alias whose value is ``None`` yields a present
    canonical key holding ``None`` so the caller can distinguish "omitted"
    from "explicitly null".
    """
    canonical: dict[str, Any] = {}
    seen: set[str] = set()
    for key in mapping:
        if key not in allowed:
            raise ValueError(f"{label}: unexpected field {key!r}")
        name = next(name for name in aliases if key in aliases[name])
        if name in seen:
            raise ValueError(f"{label}.{name}: given more than once")
        seen.add(name)
        canonical[name] = mapping[key]
    return canonical


def _parse_outcome(item: Any, label: str) -> BrowserCheckOutcome:
    if isinstance(item, BrowserCheckOutcome):
        check_id = _require_text(item.check_id, f"{label}.check_id")
        repo_scope = _require_text(item.repo_scope, f"{label}.repo_scope")
        if repo_scope not in REPO_SCOPES:
            raise ValueError(f"{label}.repo_scope: {_SCOPE_ERROR}")
        return BrowserCheckOutcome(
            check_id=check_id,
            repo_scope=repo_scope,
            passed=_require_bool(item.passed, f"{label}.passed"),
            browser=_optional_text(item.browser, f"{label}.browser"),
        )

    if not isinstance(item, Mapping):
        raise TypeError(f"{label}: must be a mapping or BrowserCheckOutcome")
    fields = _canonical_fields(item, _OUTCOME_ALIASES, _OUTCOME_FIELDS, label)
    for required in ("check_id", "repo_scope", "passed"):
        if required not in fields:
            raise ValueError(f"{label}: missing {required}")

    check_id = _require_text(fields["check_id"], f"{label}.check_id")
    repo_scope = _require_text(fields["repo_scope"], f"{label}.repo_scope")
    if repo_scope not in REPO_SCOPES:
        raise ValueError(f"{label}.repo_scope: {_SCOPE_ERROR}")
    passed = _require_bool(fields["passed"], f"{label}.passed")
    browser = _optional_text(fields.get("browser"), f"{label}.browser")
    return BrowserCheckOutcome(check_id, repo_scope, passed, browser)


def _parse_receipt(item: Any, label: str) -> GradedReceipt:
    if isinstance(item, GradedReceipt):
        return GradedReceipt(
            receipt_id=_require_text(item.receipt_id, f"{label}.receipt_id"),
            check_id=_require_text(item.check_id, f"{label}.check_id"),
            settled=_require_bool(item.settled, f"{label}.settled"),
            digest=_normalize_digest(item.digest, f"{label}.digest"),
        )

    if not isinstance(item, Mapping):
        raise TypeError(f"{label}: must be a mapping or GradedReceipt")
    fields = _canonical_fields(item, _RECEIPT_ALIASES, _RECEIPT_FIELDS, label)
    for required in ("receipt_id", "check_id", "settled"):
        if required not in fields:
            raise ValueError(f"{label}: missing {required}")

    return GradedReceipt(
        receipt_id=_require_text(fields["receipt_id"], f"{label}.receipt_id"),
        check_id=_require_text(fields["check_id"], f"{label}.check_id"),
        settled=_require_bool(fields["settled"], f"{label}.settled"),
        digest=_normalize_digest(fields.get("digest"), f"{label}.digest"),
    )


def _require_iterable(value: Any, field: str, what: str) -> None:
    if isinstance(value, (str, bytes, bytearray, Mapping)) or not isinstance(
        value, Iterable
    ):
        raise TypeError(f"{field}: must be an iterable of {what}")


def _validate_netuid(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError("netuid: must be an integer")
    if not 0 <= value <= 65535:
        raise ValueError("netuid: must be between 0 and 65535")
    return value


def pair_eval_receipts(
    outcomes: Iterable[Mapping[str, Any] | BrowserCheckOutcome],
    receipts: Iterable[Mapping[str, Any] | GradedReceipt],
    *,
    netuid: int = DEFAULT_NETUID,
) -> dict[str, Any]:
    """Pair browser-verification check outcomes with Graded receipts, one to one.

    Returns the JSON-compatible report described in the module docstring.
    ``pairs`` follows the order of ``outcomes``; the report depends only on
    the multiset of outcomes and receipts.  Raises :class:`TypeError` or
    :class:`ValueError` naming the first invalid outcome or receipt, an
    unpaired check, a duplicate identifier or an unknown check.
    """
    netuid = _validate_netuid(netuid)
    _require_iterable(outcomes, "outcomes", "browser check outcomes")
    _require_iterable(receipts, "receipts", "Graded receipts")

    parsed_outcomes: list[BrowserCheckOutcome] = []
    check_index: dict[str, int] = {}
    for index, item in enumerate(outcomes):
        outcome = _parse_outcome(item, f"outcomes[{index}]")
        if outcome.check_id in check_index:
            raise ValueError(
                f"outcomes[{index}].check_id: duplicate check_id {outcome.check_id!r}"
            )
        check_index[outcome.check_id] = index
        parsed_outcomes.append(outcome)

    receipt_by_check: dict[str, GradedReceipt] = {}
    seen_receipts: set[str] = set()
    for index, item in enumerate(receipts):
        receipt = _parse_receipt(item, f"receipts[{index}]")
        if receipt.receipt_id in seen_receipts:
            raise ValueError(
                f"receipts[{index}].receipt_id: duplicate receipt_id {receipt.receipt_id!r}"
            )
        seen_receipts.add(receipt.receipt_id)
        if receipt.check_id not in check_index:
            raise ValueError(
                f"receipts[{index}].check_id: unknown check_id {receipt.check_id!r}"
            )
        if receipt.check_id in receipt_by_check:
            raise ValueError(
                f"receipts[{index}].check_id: duplicate receipt for check_id "
                f"{receipt.check_id!r}"
            )
        receipt_by_check[receipt.check_id] = receipt

    pairs: list[dict[str, Any]] = []
    settled_count = 0
    for index, outcome in enumerate(parsed_outcomes):
        receipt = receipt_by_check.get(outcome.check_id)
        if receipt is None:
            raise ValueError(
                f"outcomes[{index}].check_id: no receipt for check_id {outcome.check_id!r}"
            )
        if receipt.settled:
            settled_count += 1
        pairs.append(
            {
                "check_id": outcome.check_id,
                "repo_scope": outcome.repo_scope,
                "browser": outcome.browser,
                "passed": outcome.passed,
                "receipt_id": receipt.receipt_id,
                "settled": receipt.settled,
                "digest": receipt.digest,
            }
        )

    return {
        "schema_version": EVAL_RECEIPT_SCHEMA_VERSION,
        "netuid": netuid,
        "pair_count": len(pairs),
        "settled_count": settled_count,
        "unsettled_count": len(pairs) - settled_count,
        "pairs": pairs,
    }


def render_eval_receipts_json(report: Mapping[str, Any]) -> str:
    """Serialize a pairing report to compact, deterministic JSON text.

    Keys are sorted and separators are ``","`` and ``":"`` so equal reports
    always render to identical text.  Raises :class:`TypeError` for a
    non-mapping report or a value that is not JSON-compatible, and
    :class:`ValueError` for non-finite numbers or circular references.
    """
    if not isinstance(report, Mapping):
        raise TypeError("report: must be a mapping")
    normalized = _json_copy(report, "report", active=set())
    return json.dumps(
        normalized,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    )


def _json_copy(value: Any, label: str, *, active: set[int]) -> Any:
    """Return a plain JSON copy of ``value``, rejecting ambiguous content."""
    if value is None or isinstance(value, (bool, str)):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"{label}: non-finite numbers are not valid JSON")
        return value
    if isinstance(value, (Mapping, list, tuple)):
        marker = id(value)
        if marker in active:
            raise ValueError(f"{label}: circular reference detected")
        active.add(marker)
        try:
            if isinstance(value, Mapping):
                if any(not isinstance(key, str) for key in value):
                    raise TypeError(f"{label}: object keys must be strings")
                return {
                    key: _json_copy(value[key], f"{label}.{key}", active=active)
                    for key in sorted(value)
                }
            return [
                _json_copy(item, f"{label}[{index}]", active=active)
                for index, item in enumerate(value)
            ]
        finally:
            active.remove(marker)
    raise TypeError(f"{label}: type {type(value).__name__} is not JSON serializable")
