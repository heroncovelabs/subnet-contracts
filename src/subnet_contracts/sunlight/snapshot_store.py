"""Append-only, in-memory observations of public records.

A :class:`SnapshotRecord` stores the exact raw bytes captured for a public
source together with objective public-record measurements: the source URL,
jurisdiction identifier, retrieval timestamp, observation window, and fetch
status.  The module adds no interpretation, scoring, or personal data.

Records are content-addressed.  ``sha256`` is the lowercase hexadecimal
SHA-256 digest of exactly ``raw_bytes``; no decoding, canonicalization, or
newline normalization is applied before hashing.  The internal content map
may deduplicate identical raw content, but distinct observations remain
separate records even when their bytes and digest are equal.

The store is append-only and lives only in memory.  It performs no network
access and reads no wall clock; callers supply all timestamps.  Naive
ISO-8601 timestamps are interpreted as UTC, aware values are converted to UTC,
and normalized values use a trailing ``Z``.  ``retrieved_at`` is not required
to fall inside the observation window, and backfilled observations may be
added out of order.

The digest is unkeyed.  It can reveal accidental corruption or naive
tampering, but it is not provenance or authentication and cannot prove that a
public source actually served the recorded bytes.

Validation raises ``TypeError`` for wrong Python types and ``ValueError`` for
invalid values.  :func:`verify_snapshot_integrity` is the deliberate
exception: every malformed input makes it return ``False`` rather than raise.
"""

import hashlib
import hmac
import ipaddress
import re
import unicodedata
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlsplit

__all__ = ["SnapshotRecord", "SnapshotStore", "verify_snapshot_integrity"]

_FETCH_STATUSES = frozenset({"complete", "partial", "failed"})
_SHA256_HEX_RE = re.compile(r"[0-9a-f]{64}")
_EXTENDED_DATE_PREFIX_RE = re.compile(r"^\d{4}-\d{2}-\d{2}")


def _contains_control(value: str) -> bool:
    return any(unicodedata.category(char) == "Cc" for char in value)


def _contains_control_or_whitespace(value: str) -> bool:
    return any(
        char.isspace() or unicodedata.category(char) == "Cc" for char in value
    )


def _normalize_raw_bytes(value: Any) -> bytes:
    if isinstance(value, bytes):
        return bytes(value)
    if isinstance(value, bytearray):
        return bytes(value)
    raise TypeError("raw_bytes must be bytes or bytearray")


def _normalize_sha256(value: Any) -> str:
    if not isinstance(value, str):
        raise TypeError("sha256 must be a string")
    if _SHA256_HEX_RE.fullmatch(value) is None:
        raise ValueError("sha256 must be exactly 64 lowercase hexadecimal characters")
    return value


def _normalize_source_url(value: Any) -> str:
    if not isinstance(value, str):
        raise TypeError("source_url must be a string")
    if not value:
        raise ValueError("source_url must be a non-empty absolute HTTP(S) URL")
    if _contains_control_or_whitespace(value):
        raise ValueError("source_url must not contain whitespace or control characters")

    try:
        parts = urlsplit(value)
        hostname = parts.hostname
        # Accessing port validates malformed and out-of-range port values.
        parts.port
    except ValueError:
        raise ValueError("source_url is not a valid absolute HTTP(S) URL") from None

    if parts.scheme.lower() not in ("http", "https"):
        raise ValueError("source_url must use the http or https scheme")
    if not hostname:
        raise ValueError("source_url must include a hostname")
    if parts.username is not None or parts.password is not None:
        raise ValueError("source_url must not include a username or password")
    if parts.netloc.endswith(":"):
        raise ValueError("source_url must not include an empty port")
    if ":" in hostname:
        if not parts.netloc.startswith("[") or "]" not in parts.netloc:
            raise ValueError("source_url IPv6 literals must be bracketed")
        address, separator, zone = hostname.partition("%")
        if separator and not zone:
            raise ValueError("source_url contains an empty IPv6 zone identifier")
        try:
            ipaddress.IPv6Address(address)
        except ValueError:
            raise ValueError("source_url contains a malformed IPv6 literal") from None
    return value


def _normalize_jurisdiction_id(value: Any) -> str:
    if not isinstance(value, str):
        raise TypeError("jurisdiction_id must be a string")
    if not value.strip():
        raise ValueError("jurisdiction_id must be non-empty after stripping")
    if _contains_control(value):
        raise ValueError("jurisdiction_id must not contain control characters")
    # Preserve the nonblank value exactly, including surrounding whitespace.
    return value


def _parse_timestamp(value: Any, field: str) -> datetime:
    if not isinstance(value, str):
        raise TypeError(f"{field} must be an ISO-8601 string")
    text = value
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    # datetime.fromisoformat accepts arbitrary single-character separators and
    # can misread a date followed directly by an offset.  Require the normal
    # extended-date separator before delegating to the stdlib parser.
    if (
        _EXTENDED_DATE_PREFIX_RE.match(text)
        and len(text) > 10
        and text[10] not in "Tt "
    ):
        raise ValueError(f"{field} must be a valid ISO-8601 timestamp")
    try:
        parsed = datetime.fromisoformat(text)
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(f"{field} must be a valid ISO-8601 timestamp") from None


def _format_timestamp(value: datetime) -> str:
    text = value.astimezone(timezone.utc).isoformat()
    if text.endswith("+00:00"):
        return text[:-6] + "Z"
    return text


def _normalize_timestamp(value: Any, field: str) -> str:
    return _format_timestamp(_parse_timestamp(value, field))


def _normalize_observation_window(value: Any) -> tuple[str, str]:
    if isinstance(value, Mapping):
        if "start" in value and "end" in value:
            raw_start, raw_end = value["start"], value["end"]
        elif "window_start" in value and "window_end" in value:
            raw_start, raw_end = value["window_start"], value["window_end"]
        elif "start" in value or "end" in value:
            raise ValueError(
                "observation_window mapping must contain both start and end"
            )
        elif "window_start" in value or "window_end" in value:
            raise ValueError(
                "observation_window mapping must contain both "
                "window_start and window_end"
            )
        else:
            raise ValueError(
                "observation_window mapping must contain start/end or "
                "window_start/window_end"
            )
    elif isinstance(value, (tuple, list)):
        if len(value) != 2:
            raise ValueError("observation_window must contain exactly two endpoints")
        raw_start, raw_end = value
    else:
        raise TypeError(
            "observation_window must be a 2-item tuple/list or a mapping"
        )

    start = _parse_timestamp(raw_start, "observation_window start")
    end = _parse_timestamp(raw_end, "observation_window end")
    if start > end:
        raise ValueError("observation_window start must be <= end")
    return _format_timestamp(start), _format_timestamp(end)


def _normalize_fetch_status(value: Any) -> str:
    if not isinstance(value, str):
        raise TypeError("fetch_status must be a string")
    if value not in _FETCH_STATUSES:
        raise ValueError("fetch_status must be one of complete, partial, failed")
    return value


@dataclass(frozen=True)
class SnapshotRecord:
    """One immutable observation of raw public-record content.

    ``sha256`` is validated for shape but deliberately not checked against
    ``raw_bytes`` here, so :func:`verify_snapshot_integrity` can detect a
    malformed or tampered record.  ``jurisdiction_id`` is validated as
    nonblank after stripping but otherwise preserved exactly.
    """

    raw_bytes: bytes
    sha256: str
    source_url: str
    jurisdiction_id: str
    retrieved_at: str
    observation_window: tuple[str, str]
    fetch_status: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "raw_bytes", _normalize_raw_bytes(self.raw_bytes))
        object.__setattr__(self, "sha256", _normalize_sha256(self.sha256))
        object.__setattr__(self, "source_url", _normalize_source_url(self.source_url))
        object.__setattr__(
            self, "jurisdiction_id", _normalize_jurisdiction_id(self.jurisdiction_id)
        )
        object.__setattr__(
            self, "retrieved_at", _normalize_timestamp(self.retrieved_at, "retrieved_at")
        )
        object.__setattr__(
            self,
            "observation_window",
            _normalize_observation_window(self.observation_window),
        )
        object.__setattr__(
            self, "fetch_status", _normalize_fetch_status(self.fetch_status)
        )

    @property
    def content_sha256(self) -> str:
        """Alias for the content digest."""
        return self.sha256

    @property
    def captured_bytes(self) -> bytes:
        """Alias for the exact captured bytes."""
        return self.raw_bytes

    @property
    def size_bytes(self) -> int:
        return len(self.raw_bytes)

    @property
    def window_start(self) -> str:
        return self.observation_window[0]

    @property
    def window_end(self) -> str:
        return self.observation_window[1]


class SnapshotStore:
    """Append-only in-memory collection of :class:`SnapshotRecord` objects."""

    def __init__(self, records: Iterable[SnapshotRecord] = ()) -> None:
        self._records: list[SnapshotRecord] = []
        self._unique: dict[SnapshotRecord, SnapshotRecord] = {}
        self._by_digest: dict[str, SnapshotRecord] = {}
        self._content: dict[str, bytes] = {}
        for record in records:
            if not isinstance(record, SnapshotRecord):
                raise TypeError("records must contain only SnapshotRecord instances")
            if not verify_snapshot_integrity(record):
                raise ValueError("records must contain only integrity-valid snapshots")
            self._append(record)

    def _append(self, record: SnapshotRecord) -> SnapshotRecord:
        existing = self._unique.get(record)
        if existing is not None:
            return existing
        self._unique[record] = record
        self._records.append(record)
        self._by_digest[record.sha256] = record
        if record.sha256 not in self._content:
            self._content[record.sha256] = record.raw_bytes
        return record

    def add(
        self,
        raw_bytes: bytes,
        *,
        source_url: str,
        jurisdiction_id: str,
        retrieved_at: str,
        observation_window: tuple[str, str],
        fetch_status: str = "complete",
    ) -> SnapshotRecord:
        """Append an observation and return it, or return the exact duplicate."""
        normalized_raw = _normalize_raw_bytes(raw_bytes)
        digest = hashlib.sha256(normalized_raw).hexdigest()
        record = SnapshotRecord(
            raw_bytes=normalized_raw,
            sha256=digest,
            source_url=source_url,
            jurisdiction_id=jurisdiction_id,
            retrieved_at=retrieved_at,
            observation_window=observation_window,
            fetch_status=fetch_status,
        )
        return self._append(record)

    put = add
    store = add
    add_snapshot = add

    def records(
        self,
        *,
        jurisdiction_id: str | None = None,
        source_url: str | None = None,
        fetch_status: str | None = None,
    ) -> tuple[SnapshotRecord, ...]:
        """Return matching records in append order, using exact filters."""
        return tuple(
            record
            for record in self._records
            if (jurisdiction_id is None or record.jurisdiction_id == jurisdiction_id)
            and (source_url is None or record.source_url == source_url)
            and (fetch_status is None or record.fetch_status == fetch_status)
        )

    def history(
        self, *, jurisdiction_id: str, source_url: str
    ) -> tuple[SnapshotRecord, ...]:
        """Return the append-order history for one jurisdiction and URL."""
        return tuple(
            record
            for record in self._records
            if record.jurisdiction_id == jurisdiction_id
            and record.source_url == source_url
        )

    def get(self, sha256: str) -> SnapshotRecord:
        """Return the most recently appended record for ``sha256``."""
        try:
            return self._by_digest[sha256]
        except (KeyError, TypeError):
            raise KeyError(sha256) from None

    def get_bytes(self, sha256: str) -> bytes:
        """Return the immutable raw content stored for ``sha256``."""
        try:
            return self._content[sha256]
        except (KeyError, TypeError):
            raise KeyError(sha256) from None

    def latest(
        self,
        *,
        jurisdiction_id: str | None = None,
        source_url: str | None = None,
    ) -> SnapshotRecord | None:
        """Return the last appended match, including partial/failed fetches."""
        for record in reversed(self._records):
            if (
                jurisdiction_id is None or record.jurisdiction_id == jurisdiction_id
            ) and (source_url is None or record.source_url == source_url):
                return record
        return None

    def latest_complete(
        self,
        *,
        jurisdiction_id: str | None = None,
        source_url: str | None = None,
    ) -> SnapshotRecord | None:
        """Return the last appended matching record with complete status."""
        for record in reversed(self._records):
            if record.fetch_status != "complete":
                continue
            if (
                jurisdiction_id is None or record.jurisdiction_id == jurisdiction_id
            ) and (source_url is None or record.source_url == source_url):
                return record
        return None

    def __len__(self) -> int:
        return len(self._records)

    def __iter__(self) -> Iterator[SnapshotRecord]:
        return iter(tuple(self._records))

    @staticmethod
    def compare(before: SnapshotRecord, after: SnapshotRecord) -> dict:
        """Return independent factual differences between two snapshots."""
        if not isinstance(before, SnapshotRecord):
            raise TypeError("before must be a SnapshotRecord")
        if not isinstance(after, SnapshotRecord):
            raise TypeError("after must be a SnapshotRecord")

        captured_bytes_changed = before.raw_bytes != after.raw_bytes
        source_url_changed = before.source_url != after.source_url
        return {
            "captured_bytes_changed": captured_bytes_changed,
            "content_changed": captured_bytes_changed,
            "source_url_changed": source_url_changed,
            "url_changed": source_url_changed,
            "fetch_status_changed": before.fetch_status != after.fetch_status,
            "fetch_status_before": before.fetch_status,
            "fetch_status_after": after.fetch_status,
            "observation_window_changed": (
                before.observation_window != after.observation_window
            ),
            "retrieved_at_changed": before.retrieved_at != after.retrieved_at,
        }


def verify_snapshot_integrity(
    snapshot: SnapshotRecord, raw_bytes: bytes | bytearray | None = None
) -> bool:
    """Return whether ``snapshot`` has a valid digest for the captured bytes.

    With one argument, the record type, lowercase digest shape, and
    ``sha256(snapshot.raw_bytes) == snapshot.sha256`` are checked.  The
    optional ``raw_bytes`` argument supplies alternate bytes to hash and
    accepts only bytes or bytearray.  Malformed inputs return ``False`` and
    nothing is mutated.
    """
    try:
        if not isinstance(snapshot, SnapshotRecord):
            return False
        digest = snapshot.sha256
        if not isinstance(digest, str) or _SHA256_HEX_RE.fullmatch(digest) is None:
            return False
        if raw_bytes is None:
            candidate = snapshot.raw_bytes
            if not isinstance(candidate, bytes):
                return False
        else:
            if not isinstance(raw_bytes, (bytes, bytearray)):
                return False
            candidate = raw_bytes
        actual = hashlib.sha256(candidate).hexdigest()
        return hmac.compare_digest(actual, digest)
    except Exception:
        return False