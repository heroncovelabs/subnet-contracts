"""In-memory index of original official agendas, minutes and dockets.

:class:`SourceDocumentVault` keeps the exact bytes of each PDF or HTML source
document together with its provenance: the official URL, the SHA-256 checksum
of those bytes, every retrieval timestamp and a durable citation ID.

A citation ID depends only on the jurisdiction, document type, official URL
and content checksum (see :func:`derive_citation_id`).  Re-fetching unchanged
bytes therefore keeps the ID and records another retrieval, while changed
bytes at the same URL become a new document and the earlier one is retained.

Only the Python standard library is used.  No wall-clock time or network
access is consulted: callers supply the bytes and timestamps.  That a URL is
official is asserted by the caller, and the unkeyed checksum detects changed
bytes but does not authenticate where they came from.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterator
from dataclasses import asdict, dataclass, replace
from datetime import date, datetime, timezone
from typing import Any
from urllib.parse import urlsplit

__all__ = [
    "DOCUMENT_TYPES",
    "MEDIA_TYPES",
    "SourceDocument",
    "SourceDocumentVault",
    "derive_citation_id",
]

DOCUMENT_TYPES = ("agenda", "minutes", "docket")
MEDIA_TYPES = ("application/pdf", "text/html")

_SHA256_HEX = re.compile(r"[0-9a-f]{64}")
_ISO_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_HTML_START = re.compile(
    r"(?:\s|<!--.*?-->|<\?xml[^>]*\?>)*<(?:!doctype\s+html|html|head|body|meta|title)(?=[\s/>])",
    re.IGNORECASE | re.DOTALL,
)


@dataclass(frozen=True)
class SourceDocument:
    """Provenance of one indexed document; ``retrievals`` is sorted UTC text."""

    citation_id: str
    jurisdiction_id: str
    document_type: str
    media_type: str
    official_url: str
    sha256: str
    size_bytes: int
    retrievals: tuple[str, ...]
    title: str | None = None
    meeting_date: str | None = None

    @property
    def first_retrieved_at(self) -> str:
        return self.retrievals[0]

    @property
    def last_retrieved_at(self) -> str:
        return self.retrievals[-1]

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-compatible copy of the provenance fields."""
        return {**asdict(self), "retrievals": list(self.retrievals)}


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{label} must be a string")
    if not value.strip() or not value.strip().isprintable():
        raise ValueError(f"{label} must be non-empty printable text")
    return value.strip()


def _url(value: Any) -> str:
    if not isinstance(value, str):
        raise TypeError("official_url must be a string")
    if not value.isprintable() or any(c.isspace() or c in '<>"' for c in value):
        raise ValueError("official_url must not contain whitespace, quotes or angle brackets")
    parts = urlsplit(value)
    parts.port  # raises ValueError for a malformed or out-of-range port
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("official_url must be an absolute http(s) URL")
    if parts.username is not None or parts.password is not None:
        raise ValueError("official_url must not embed credentials")
    return value


def _timestamp(value: Any) -> str:
    if not isinstance(value, str):
        raise TypeError("retrieved_at must be an ISO 8601 string")
    text = value[:-1] + "+00:00" if value.endswith(("Z", "z")) else value
    try:
        parsed = datetime.fromisoformat(text)
        if parsed.utcoffset() is None:
            raise ValueError("retrieved_at must include a UTC offset")
        parsed = parsed.astimezone(timezone.utc)
    except OverflowError:
        raise ValueError("retrieved_at is out of range") from None
    # Fixed width, so that lexical order is chronological order.
    return parsed.replace(tzinfo=None).isoformat(timespec="microseconds") + "Z"


def _meeting_date(value: Any) -> str:
    if not isinstance(value, str):
        raise TypeError("meeting_date must be a string")
    if not _ISO_DATE.fullmatch(value):
        raise ValueError("meeting_date must be YYYY-MM-DD")
    date.fromisoformat(value)  # rejects impossible calendar dates
    return value


def _sniff_media_type(content: bytes) -> str:
    if content.startswith(b"%PDF-"):
        return "application/pdf"
    encoding = "utf-16" if content.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
    if _HTML_START.match(content.decode(encoding, errors="replace")):
        return "text/html"
    raise ValueError("content is not a recognisable PDF or HTML document")


def _canonical(value: Any) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")


def derive_citation_id(
    jurisdiction_id: str, document_type: str, official_url: str, sha256: str
) -> str:
    """Return the durable ``sdv1:<hex>`` citation ID for one document."""
    jurisdiction = _text(jurisdiction_id, "jurisdiction_id")
    if document_type not in DOCUMENT_TYPES:
        raise ValueError(f"document_type must be one of {', '.join(DOCUMENT_TYPES)}")
    if not isinstance(sha256, str) or not _SHA256_HEX.fullmatch(sha256):
        raise ValueError("sha256 must be 64 lowercase hex characters")
    identity = [jurisdiction, document_type, _url(official_url), sha256]
    return "sdv1:" + hashlib.sha256(_canonical(identity)).hexdigest()


class SourceDocumentVault:
    """Append-only, in-memory collection of :class:`SourceDocument` records."""

    def __init__(self) -> None:
        self._documents: dict[str, SourceDocument] = {}
        self._content: dict[str, bytes] = {}

    def add(
        self,
        content: bytes | bytearray,
        *,
        jurisdiction_id: str,
        document_type: str,
        official_url: str,
        retrieved_at: str,
        title: str | None = None,
        meeting_date: str | None = None,
    ) -> SourceDocument:
        """Index fetched bytes and return their current record.

        The media type is read from the bytes themselves.  Adding a known
        document records the retrieval and may fill in a missing ``title`` or
        ``meeting_date``; contradicting a stored value raises ``ValueError``.
        A rejected call leaves the vault unchanged.
        """
        if not isinstance(content, (bytes, bytearray)):
            raise TypeError("content must be bytes or bytearray")
        content = bytes(content)
        media_type = _sniff_media_type(content)
        sha256 = hashlib.sha256(content).hexdigest()
        citation_id = derive_citation_id(jurisdiction_id, document_type, official_url, sha256)
        retrieved = _timestamp(retrieved_at)
        given = {
            "title": None if title is None else _text(title, "title"),
            "meeting_date": None if meeting_date is None else _meeting_date(meeting_date),
        }

        known = self._documents.get(citation_id)
        if known is None:
            document = SourceDocument(
                citation_id=citation_id,
                jurisdiction_id=jurisdiction_id.strip(),
                document_type=document_type,
                media_type=media_type,
                official_url=official_url,
                sha256=sha256,
                size_bytes=len(content),
                retrievals=(retrieved,),
                **given,
            )
        else:
            updates = {key: value for key, value in given.items() if value is not None}
            for key, value in updates.items():
                if getattr(known, key) not in (None, value):
                    raise ValueError(f"{key} conflicts with the indexed document")
            document = replace(
                known,
                retrievals=tuple(sorted({*known.retrievals, retrieved})),
                **updates,
            )
        self._documents[citation_id] = document
        self._content[sha256] = content
        return document

    def get(self, citation_id: str) -> SourceDocument:
        """Return the record for ``citation_id`` or raise ``KeyError``."""
        return self._documents[citation_id]

    def get_bytes(self, citation_id: str) -> bytes:
        """Return the original bytes behind ``citation_id``."""
        return self._content[self.get(citation_id).sha256]

    def find(
        self,
        *,
        jurisdiction_id: str | None = None,
        document_type: str | None = None,
        official_url: str | None = None,
        sha256: str | None = None,
        meeting_date: str | None = None,
    ) -> tuple[SourceDocument, ...]:
        """Return exact matches, ordered by first retrieval then citation ID."""
        filters = {
            "jurisdiction_id": jurisdiction_id,
            "document_type": document_type,
            "official_url": official_url,
            "sha256": sha256,
            "meeting_date": meeting_date,
        }
        matches = (
            document
            for document in self._documents.values()
            if all(v is None or getattr(document, k) == v for k, v in filters.items())
        )
        return tuple(sorted(matches, key=lambda d: (d.first_retrieved_at, d.citation_id)))

    def verify(self, citation_id: str, content: bytes | bytearray) -> bool:
        """Return whether ``content`` is exactly what ``citation_id`` cites."""
        document = self.get(citation_id)
        if not isinstance(content, (bytes, bytearray)):
            raise TypeError("content must be bytes or bytearray")
        return hashlib.sha256(content).hexdigest() == document.sha256

    def to_index_json(self) -> str:
        """Serialise all provenance records (not the bytes) deterministically."""
        documents = [self._documents[key].to_dict() for key in sorted(self._documents)]
        return _canonical({"documents": documents}).decode("utf-8") + "\n"

    def __len__(self) -> int:
        return len(self._documents)

    def __iter__(self) -> Iterator[SourceDocument]:
        return iter(self.find())
