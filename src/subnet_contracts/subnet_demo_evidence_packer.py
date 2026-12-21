"""Deterministic evidence packages for partner demos of Graded subnet work.

The public entry points are :func:`pack_demo_evidence`, which compiles repo
links and Graded run records into a plain dict, and
:func:`render_demo_evidence_markdown`, which turns that dict into external
markdown signed as ``The Ormas team``.

Input shapes
------------
Each repo is a mapping with a ``visibility`` of ``"public"`` or ``"private"``
and an ``https://`` ``url``::

    {"visibility": "public", "url": "https://example.org/demo"}

Each Graded run is a mapping that names the repo it ran against, the receipt
it produced, its status, its wall time in seconds and whether it passed::

    {
        "repo_url": "https://example.org/demo",
        "receipt_id": "rcpt-001",
        "status": "accepted",
        "wall_time_s": "12.5",
        "passed": True,
    }

``status`` is compared case-insensitively after stripping whitespace; a run is
*accepted* when its status is ``"accepted"``.  ``wall_time_s`` is a
:class:`decimal.Decimal`, an ``int`` or a decimal string that is finite and
non-negative; floats are rejected because their binary representation is not
exact.  Every other key is ignored and never copied into the package, so
private settlement details cannot leak into partner-facing text.

The package depends only on the multiset of repos and runs, never on their
order, and inputs are never mutated.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from decimal import ROUND_HALF_EVEN, Decimal, InvalidOperation
from typing import Any
from urllib.parse import urlsplit

__all__ = [
    "ACCEPTED_STATUS",
    "REPO_LABELS",
    "SIGNATURE",
    "pack_demo_evidence",
    "render_demo_evidence_markdown",
]

ACCEPTED_STATUS = "accepted"
SIGNATURE = "The Ormas team"
REPO_LABELS = {"public": "public repo", "private": "private repo"}

# Pass rates are ratios of counts and may not terminate (1/3), so they are
# rounded half-even to this fixed scale.  Medians are exact.
_RATE_QUANTUM = Decimal("0.0001")


def _require_iterable(value: Any, label: str) -> None:
    if isinstance(value, (str, bytes, bytearray, Mapping)) or not isinstance(
        value, Iterable
    ):
        raise TypeError(f"{label}: must be an iterable of mappings")


def _require_text(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{label}: must be a string")
    text = value.strip()
    if not text:
        raise ValueError(f"{label}: must be non-empty")
    return text


def _validate_url(value: Any, label: str) -> str:
    url = _require_text(value, label)
    if any(char.isspace() for char in url):
        raise ValueError(f"{label}: must not contain whitespace")
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.netloc:
        raise ValueError(f"{label}: must be an https URL with a host")
    return url


def _validate_wall_time(value: Any, label: str) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (Decimal, int, str)):
        raise TypeError(f"{label}: must be a Decimal, int or decimal string")
    if isinstance(value, str):
        try:
            seconds = Decimal(value.strip())
        except InvalidOperation:
            raise ValueError(f"{label}: not a valid decimal string") from None
    else:
        seconds = Decimal(value)
    if not seconds.is_finite():
        raise ValueError(f"{label}: must be finite")
    if seconds < 0:
        raise ValueError(f"{label}: must be >= 0")
    # Fold -0 into +0 while keeping the declared scale.
    return seconds.copy_abs()


def _median(values: list[Decimal]) -> Decimal | None:
    if not values:
        return None
    # Break ties between equal values of different scale (1.0 vs 1.00) so the
    # reported median never depends on input order.
    ordered = sorted(values, key=lambda value: (value, value.as_tuple().exponent))
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2


def _pass_rate(passed: int, total: int) -> Decimal | None:
    if not total:
        return None
    return (Decimal(passed) / Decimal(total)).quantize(
        _RATE_QUANTUM, rounding=ROUND_HALF_EVEN
    )


def _stats(runs: list[dict[str, Any]]) -> dict[str, Any]:
    passed = sum(1 for run in runs if run["passed"])
    return {
        "run_count": len(runs),
        "accepted_count": sum(1 for run in runs if run["accepted"]),
        "passed_count": passed,
        "pass_rate": _pass_rate(passed, len(runs)),
        "median_wall_time_s": _median([run["wall_time_s"] for run in runs]),
    }


def _validate_repos(repos: Iterable[Mapping[str, Any]]) -> dict[str, str]:
    _require_iterable(repos, "repos")
    visibility_by_url: dict[str, str] = {}
    for index, repo in enumerate(repos):
        label = f"repos[{index}]"
        if not isinstance(repo, Mapping):
            raise TypeError(f"{label}: must be a mapping")
        for key in ("visibility", "url"):
            if key not in repo:
                raise ValueError(f"{label}: missing {key}")
        visibility = _require_text(repo["visibility"], f"{label}.visibility").lower()
        if visibility not in REPO_LABELS:
            raise ValueError(f"{label}.visibility: must be 'public' or 'private'")
        url = _validate_url(repo["url"], f"{label}.url")
        if url in visibility_by_url:
            raise ValueError(f"{label}.url: duplicate repo {url}")
        visibility_by_url[url] = visibility
    if not visibility_by_url:
        raise ValueError("repos: at least one repo is required")
    return visibility_by_url


def _validate_runs(
    runs: Iterable[Mapping[str, Any]], known_urls: Mapping[str, str]
) -> list[dict[str, Any]]:
    _require_iterable(runs, "runs")
    validated: list[dict[str, Any]] = []
    seen_receipts: set[str] = set()
    for index, run in enumerate(runs):
        label = f"runs[{index}]"
        if not isinstance(run, Mapping):
            raise TypeError(f"{label}: must be a mapping")
        for key in ("repo_url", "receipt_id", "status", "wall_time_s", "passed"):
            if key not in run:
                raise ValueError(f"{label}: missing {key}")
        repo_url = _validate_url(run["repo_url"], f"{label}.repo_url")
        if repo_url not in known_urls:
            raise ValueError(f"{label}.repo_url: unknown repo {repo_url}")
        receipt_id = _require_text(run["receipt_id"], f"{label}.receipt_id")
        if receipt_id in seen_receipts:
            raise ValueError(f"{label}.receipt_id: duplicate receipt {receipt_id}")
        seen_receipts.add(receipt_id)
        status = _require_text(run["status"], f"{label}.status").lower()
        if not isinstance(run["passed"], bool):
            raise TypeError(f"{label}.passed: must be a bool")
        validated.append(
            {
                "repo_url": repo_url,
                "receipt_id": receipt_id,
                "accepted": status == ACCEPTED_STATUS,
                "wall_time_s": _validate_wall_time(
                    run["wall_time_s"], f"{label}.wall_time_s"
                ),
                "passed": run["passed"],
            }
        )
    return validated


def pack_demo_evidence(
    title: str,
    repos: Iterable[Mapping[str, Any]],
    runs: Iterable[Mapping[str, Any]],
) -> dict[str, Any]:
    """Compile a partner demo evidence package from *repos* and Graded *runs*.

    Returns a dict with exactly these keys:

    - ``title``: the stripped demo title.
    - ``repos``: one entry per repo, sorted by URL, each holding ``label``
      (``"public repo"`` or ``"private repo"``), ``url``, the sorted
      ``accepted_receipt_ids`` of its accepted runs and its run statistics.
    - ``accepted_receipt_ids``: sorted IDs of every accepted run.
    - ``totals``: run statistics across all runs.
    - ``signature``: always ``"The Ormas team"``.

    Run statistics are ``run_count``, ``accepted_count``, ``passed_count``,
    ``pass_rate`` (``passed_count / run_count`` rounded half-even to four
    places, or ``None`` without runs) and ``median_wall_time_s`` (exact
    median, averaging the two middle values for an even count, or ``None``
    without runs).

    Raises ``TypeError`` or ``ValueError`` describing the first invalid input.
    """
    clean_title = _require_text(title, "title")
    visibility_by_url = _validate_repos(repos)
    validated = _validate_runs(runs, visibility_by_url)

    repo_entries = []
    for url in sorted(visibility_by_url):
        repo_runs = [run for run in validated if run["repo_url"] == url]
        repo_entries.append(
            {
                "label": REPO_LABELS[visibility_by_url[url]],
                "url": url,
                "accepted_receipt_ids": sorted(
                    run["receipt_id"] for run in repo_runs if run["accepted"]
                ),
                **_stats(repo_runs),
            }
        )

    return {
        "title": clean_title,
        "repos": repo_entries,
        "accepted_receipt_ids": sorted(
            run["receipt_id"] for run in validated if run["accepted"]
        ),
        "totals": _stats(validated),
        "signature": SIGNATURE,
    }


def _format_rate(rate: Decimal | None) -> str:
    if rate is None:
        return "n/a"
    return f"{(rate * 100).quantize(Decimal('0.01'))}%"


def _format_seconds(seconds: Decimal | None) -> str:
    return "n/a" if seconds is None else f"{seconds}s"


def render_demo_evidence_markdown(package: Mapping[str, Any]) -> str:
    """Render a package from :func:`pack_demo_evidence` as signed markdown."""
    lines = [
        f"# Partner demo evidence: {package['title']}",
        "",
        "## Graded results",
        "",
        "| Repo | Link | Runs | Accepted | Pass rate | Median wall time |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for repo in package["repos"]:
        lines.append(
            f"| {repo['label']} | {repo['url']} | {repo['run_count']} "
            f"| {repo['accepted_count']} | {_format_rate(repo['pass_rate'])} "
            f"| {_format_seconds(repo['median_wall_time_s'])} |"
        )
    totals = package["totals"]
    lines.append(
        f"| All repos | - | {totals['run_count']} | {totals['accepted_count']} "
        f"| {_format_rate(totals['pass_rate'])} "
        f"| {_format_seconds(totals['median_wall_time_s'])} |"
    )
    lines += ["", "## Accepted receipts", ""]
    receipt_ids = package["accepted_receipt_ids"]
    lines += [f"- `{receipt_id}`" for receipt_id in receipt_ids] or ["- none"]
    lines += ["", f"Signed, {package['signature']}", ""]
    return "\n".join(lines)
