"""Estimate work packet payload size and file count against transport limits.

The public entry point is :func:`estimate_packet`.  It lets a client learn,
before submitting a work packet for a public repo or private repo task (and
before it is Graded), whether the packet is likely to exceed the gateway
transport limits.

Files are given as a mapping of relative path to content (``str`` or
``bytes``) or to an explicit non-negative ``int`` size in bytes.  Text is
measured as UTF-8.  Each file is also charged a fixed per-entry overhead for
its path and framing, and the total is inflated by the base64 expansion that
JSON transport applies (4 bytes out for every 3 in).

The result is a plain dict with ``status`` of ``"ok"``, ``"warn"`` or
``"exceeded"`` and a list of human readable ``warnings``.  Everything is
deterministic and uses the standard library only.
"""

from __future__ import annotations

from typing import Any, Mapping

__all__ = [
    "DEFAULT_MAX_FILES",
    "DEFAULT_MAX_PAYLOAD_BYTES",
    "DEFAULT_WARN_RATIO",
    "PER_FILE_OVERHEAD_BYTES",
    "estimate_packet",
    "estimate_payload_bytes",
]

DEFAULT_MAX_PAYLOAD_BYTES = 8 * 1024 * 1024
DEFAULT_MAX_FILES = 500
DEFAULT_WARN_RATIO = 0.8
PER_FILE_OVERHEAD_BYTES = 64


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _file_size(path: Any, content: Any) -> int:
    if not isinstance(path, str) or not path:
        raise ValueError("file paths must be non-empty strings")
    if isinstance(content, str):
        return len(content.encode("utf-8"))
    if isinstance(content, (bytes, bytearray)):
        return len(content)
    if _is_int(content):
        if content < 0:
            raise ValueError(f"size for {path!r} must be non-negative")
        return content
    raise TypeError(f"content for {path!r} must be str, bytes or int size")


def estimate_payload_bytes(files: Mapping[str, Any]) -> int:
    """Return the estimated transport size in bytes for ``files``."""
    if not isinstance(files, Mapping):
        raise TypeError("files must be a mapping of path to content or size")
    raw = 0
    for path, content in files.items():
        raw += _file_size(path, content)
        raw += len(path.encode("utf-8")) + PER_FILE_OVERHEAD_BYTES
    # base64 expansion: ceil(raw / 3) * 4
    return -(-raw // 3) * 4


def _check_limit(name: str, value: Any) -> None:
    if not _is_int(value) or value <= 0:
        raise ValueError(f"{name} must be a positive integer")


def estimate_packet(
    files: Mapping[str, Any],
    *,
    max_payload_bytes: int = DEFAULT_MAX_PAYLOAD_BYTES,
    max_files: int = DEFAULT_MAX_FILES,
    warn_ratio: float = DEFAULT_WARN_RATIO,
) -> dict[str, Any]:
    """Estimate a packet and warn when it nears or exceeds the limits."""
    _check_limit("max_payload_bytes", max_payload_bytes)
    _check_limit("max_files", max_files)
    if isinstance(warn_ratio, bool) or not isinstance(warn_ratio, (int, float)):
        raise TypeError("warn_ratio must be a number")
    if not 0 < warn_ratio <= 1:
        raise ValueError("warn_ratio must be in (0, 1]")

    payload = estimate_payload_bytes(files)
    count = len(files)
    warnings: list[str] = []
    status = "ok"

    for label, used, limit in (
        ("payload bytes", payload, max_payload_bytes),
        ("file count", count, max_files),
    ):
        if used > limit:
            status = "exceeded"
            warnings.append(f"{label} {used} exceeds the gateway limit of {limit}")
        elif used >= limit * warn_ratio:
            if status == "ok":
                status = "warn"
            warnings.append(f"{label} {used} is near the gateway limit of {limit}")

    return {
        "status": status,
        "file_count": count,
        "estimated_payload_bytes": payload,
        "max_payload_bytes": max_payload_bytes,
        "max_files": max_files,
        "payload_ratio": payload / max_payload_bytes,
        "file_ratio": count / max_files,
        "warnings": warnings,
    }
