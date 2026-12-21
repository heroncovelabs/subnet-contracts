"""Validation of S3-compatible / Hippius content-addressed blob references.

A blob reference names an object by the SHA-256 digest of its content inside a
tenant namespace::

    <scheme>://<bucket>/<tenant>/sha256/<digest>

* ``scheme`` is ``hippius`` or ``s3``;
* ``bucket`` follows the S3 bucket naming rules (3-63 characters of lowercase
  letters, digits, ``.`` and ``-``; starts and ends alphanumeric; no ``..``;
  not formatted like an IPv4 address);
* ``tenant`` is one or more ``/``-separated segments, each 1-63 characters of
  lowercase letters, digits and ``-`` starting and ending alphanumeric;
* ``digest`` is exactly 64 lowercase hexadecimal characters.

:func:`parse_blob_ref` splits a reference into a :class:`BlobRef` and raises
:class:`ValueError` on malformed input.  :func:`validate_blob_ref` checks a
reference against an expected tenant namespace, declared size bounds and,
optionally, an expected digest or the blob bytes themselves.  It never raises
for a bad reference; it returns a :class:`BlobRefReport` listing every issue in
a fixed order.  Invalid validator configuration (bad bounds or tenant) raises.

The same rules apply to blobs published from the public repo and blobs held in
a private repo; Graded jobs rely on the report being deterministic.  Only the
Python standard library is used and inputs are never mutated.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

__all__ = [
    "BlobRef",
    "BlobRefIssue",
    "BlobRefReport",
    "DIGEST_ALGORITHM",
    "MAX_OBJECT_SIZE",
    "SUPPORTED_SCHEMES",
    "format_blob_ref",
    "parse_blob_ref",
    "validate_blob_ref",
]

DIGEST_ALGORITHM = "sha256"
SUPPORTED_SCHEMES = ("hippius", "s3")
# Largest single object accepted by S3-compatible stores (5 TiB).
MAX_OBJECT_SIZE = 5 * 1024**4

_BUCKET_RE = re.compile(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]")
_IPV4_RE = re.compile(r"\d{1,3}(\.\d{1,3}){3}")
_SEGMENT_RE = re.compile(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?")
_DIGEST_RE = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True)
class BlobRef:
    """A parsed content-addressed blob reference."""

    scheme: str
    bucket: str
    tenant: str
    digest: str

    @property
    def key(self) -> str:
        """The object key inside the bucket."""

        return f"{self.tenant}/{DIGEST_ALGORITHM}/{self.digest}"

    @property
    def uri(self) -> str:
        """The canonical reference string."""

        return f"{self.scheme}://{self.bucket}/{self.key}"


@dataclass(frozen=True)
class BlobRefIssue:
    """One validation finding: a stable ``code`` and a human ``message``."""

    code: str
    message: str


@dataclass(frozen=True)
class BlobRefReport:
    """The outcome of :func:`validate_blob_ref`."""

    ref: BlobRef | None
    issues: tuple[BlobRefIssue, ...]

    @property
    def ok(self) -> bool:
        return not self.issues

    @property
    def codes(self) -> tuple[str, ...]:
        return tuple(issue.code for issue in self.issues)


def _check_bucket(bucket: str) -> None:
    if not _BUCKET_RE.fullmatch(bucket):
        raise ValueError(f"invalid bucket name: {bucket!r}")
    if ".." in bucket or ".-" in bucket or "-." in bucket:
        raise ValueError(f"invalid bucket name: {bucket!r}")
    if _IPV4_RE.fullmatch(bucket):
        raise ValueError(f"bucket name must not be an IP address: {bucket!r}")


def _check_tenant(tenant: str) -> None:
    if not tenant:
        raise ValueError("tenant namespace must not be empty")
    for segment in tenant.split("/"):
        if not _SEGMENT_RE.fullmatch(segment):
            raise ValueError(f"invalid tenant namespace segment: {segment!r}")


def _check_digest(digest: str) -> None:
    if not _DIGEST_RE.fullmatch(digest):
        raise ValueError("digest must be 64 lowercase hexadecimal characters")


def parse_blob_ref(uri: str) -> BlobRef:
    """Parse ``uri`` into a :class:`BlobRef` or raise :class:`ValueError`."""

    if not isinstance(uri, str):
        raise TypeError("blob reference must be a string")
    scheme, sep, rest = uri.partition("://")
    if not sep:
        raise ValueError("blob reference must contain '://'")
    if scheme not in SUPPORTED_SCHEMES:
        raise ValueError(f"unsupported scheme: {scheme!r}")
    if any(char in rest for char in "?#\\") or any(c.isspace() for c in rest):
        raise ValueError("blob reference must not contain query, fragment or whitespace")

    bucket, sep, key = rest.partition("/")
    if not sep:
        raise ValueError("blob reference must include an object key")
    _check_bucket(bucket)

    parts = key.split("/")
    if len(parts) < 3 or parts[-2] != DIGEST_ALGORITHM:
        raise ValueError(
            f"object key must be '<tenant>/{DIGEST_ALGORITHM}/<digest>'"
        )
    tenant = "/".join(parts[:-2])
    digest = parts[-1]
    _check_tenant(tenant)
    _check_digest(digest)
    return BlobRef(scheme=scheme, bucket=bucket, tenant=tenant, digest=digest)


def format_blob_ref(
    bucket: str, tenant: str, digest: str, *, scheme: str = "hippius"
) -> str:
    """Build a canonical reference string, validating every component."""

    ref = BlobRef(scheme=scheme, bucket=bucket, tenant=tenant, digest=digest)
    return parse_blob_ref(ref.uri).uri


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def validate_blob_ref(
    uri: object,
    *,
    tenant: str,
    size_bytes: object,
    min_size: int = 0,
    max_size: int = MAX_OBJECT_SIZE,
    expected_digest: str | None = None,
    content: bytes | None = None,
) -> BlobRefReport:
    """Validate a blob reference and its declared size.

    ``tenant`` is the namespace the reference must live in exactly; a
    reference in a nested or sibling namespace is rejected.  ``size_bytes``
    must be an integer within ``[min_size, max_size]``.  ``expected_digest``
    (case-insensitive) must equal the referenced digest when given.  When
    ``content`` is given its SHA-256 digest and length must match the
    reference and ``size_bytes``.

    Issue codes, in report order: ``malformed_ref``, ``tenant_mismatch``,
    ``digest_mismatch``, ``content_digest_mismatch``, ``invalid_size``,
    ``size_below_min``, ``size_above_max``, ``content_size_mismatch``.
    """

    if not isinstance(tenant, str):
        raise TypeError("tenant must be a string")
    _check_tenant(tenant)
    if not _is_int(min_size) or not _is_int(max_size):
        raise TypeError("min_size and max_size must be integers")
    if min_size < 0 or max_size < min_size:
        raise ValueError("size bounds must satisfy 0 <= min_size <= max_size")
    if expected_digest is not None:
        if not isinstance(expected_digest, str):
            raise TypeError("expected_digest must be a string")
        expected_digest = expected_digest.lower()
        _check_digest(expected_digest)
    if content is not None and not isinstance(content, (bytes, bytearray)):
        raise TypeError("content must be bytes")

    issues: list[BlobRefIssue] = []
    ref: BlobRef | None = None
    try:
        ref = parse_blob_ref(uri)  # type: ignore[arg-type]
    except (TypeError, ValueError) as exc:
        issues.append(BlobRefIssue("malformed_ref", str(exc)))

    if ref is not None:
        if ref.tenant != tenant:
            issues.append(
                BlobRefIssue(
                    "tenant_mismatch",
                    f"reference is in namespace {ref.tenant!r}, expected {tenant!r}",
                )
            )
        if expected_digest is not None and ref.digest != expected_digest:
            issues.append(
                BlobRefIssue("digest_mismatch", "referenced digest differs from expected")
            )
        if content is not None and hashlib.sha256(content).hexdigest() != ref.digest:
            issues.append(
                BlobRefIssue(
                    "content_digest_mismatch",
                    "SHA-256 of content differs from referenced digest",
                )
            )

    if not _is_int(size_bytes):
        issues.append(BlobRefIssue("invalid_size", "size_bytes must be an integer"))
    else:
        if size_bytes < min_size:  # type: ignore[operator]
            issues.append(
                BlobRefIssue("size_below_min", f"size {size_bytes} is below {min_size}")
            )
        if size_bytes > max_size:  # type: ignore[operator]
            issues.append(
                BlobRefIssue("size_above_max", f"size {size_bytes} exceeds {max_size}")
            )
        if content is not None and len(content) != size_bytes:
            issues.append(
                BlobRefIssue(
                    "content_size_mismatch",
                    f"content is {len(content)} bytes, declared {size_bytes}",
                )
            )

    return BlobRefReport(ref=ref, issues=tuple(issues))
