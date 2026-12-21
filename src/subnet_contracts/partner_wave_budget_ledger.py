"""Deterministic multi-wave spend ledger for partner work on external repositories.

Partner work is commissioned in numbered waves.  Each job against an external
repository starts with a quoted ceiling and ends in exactly one outcome:

* **accepted** -- the job settled for an amount between zero and its quoted
  ceiling (inclusive);
* **rejected** -- the job cost nothing; its ceiling is released.

Until it has an outcome a job is **open** and its full ceiling counts as
committed exposure.  An optional budget per ``(repo, wave)`` caps that
exposure: a new quote is refused when the settled spend plus the ceilings of
open jobs in the wave would exceed the budget.

Every repository is registered as either a ``"public repo"`` or a
``"private repo"`` and keeps that visibility for its whole history.  Amounts
are integers in minor currency units (for example cents) so totals are exact.

Summaries are plain dicts ordered by repository name and then by wave, so the
same sequence of calls always yields the same output.  The module uses only the
Python standard library, performs no I/O, and never reads the wall clock.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

__all__ = [
    "ACCEPTED",
    "OPEN",
    "PRIVATE_REPO",
    "PUBLIC_REPO",
    "REJECTED",
    "SIGN_OFF",
    "PartnerWaveBudgetLedger",
    "WaveJob",
]

PUBLIC_REPO = "public repo"
PRIVATE_REPO = "private repo"
VISIBILITIES = (PUBLIC_REPO, PRIVATE_REPO)

OPEN = "open"
ACCEPTED = "accepted"
REJECTED = "rejected"

SIGN_OFF = "The Ormas team"


@dataclass(frozen=True)
class WaveJob:
    """One quoted job and its outcome; ``settled`` is 0 unless accepted."""

    job_id: str
    repo: str
    wave: int
    ceiling: int
    status: str = OPEN
    settled: int = 0


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _require_text(value: Any, name: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{name} must be a string")
    if not value.strip():
        raise ValueError(f"{name} must be a non-empty string")
    return value


def _require_amount(value: Any, name: str) -> int:
    if not _is_int(value):
        raise TypeError(f"{name} must be an integer amount in minor units")
    if value < 0:
        raise ValueError(f"{name} must be >= 0")
    return value


def _require_wave(value: Any) -> int:
    if not _is_int(value):
        raise TypeError("wave must be an integer")
    if value < 1:
        raise ValueError("wave must be >= 1")
    return value


def _empty_totals() -> dict[str, int]:
    return {
        "quoted_ceiling": 0,
        "settled": 0,
        "open_ceiling": 0,
        "released_ceiling": 0,
        "open_count": 0,
        "accepted_count": 0,
        "rejected_count": 0,
    }


def _add_job(totals: dict[str, int], job: WaveJob) -> None:
    totals["quoted_ceiling"] += job.ceiling
    totals[f"{job.status}_count"] += 1
    if job.status == OPEN:
        totals["open_ceiling"] += job.ceiling
    else:
        totals["settled"] += job.settled
        totals["released_ceiling"] += job.ceiling - job.settled


class PartnerWaveBudgetLedger:
    """In-memory ledger of quoted, accepted and rejected jobs per repository."""

    def __init__(self) -> None:
        self._visibility: dict[str, str] = {}
        self._budgets: dict[tuple[str, int], int] = {}
        self._jobs: dict[str, WaveJob] = {}

    def register_repo(self, repo: str, visibility: str) -> None:
        """Register ``repo`` as a ``"public repo"`` or ``"private repo"``.

        Re-registering with the same visibility is a no-op; changing it raises
        ValueError.
        """
        _require_text(repo, "repo")
        if not isinstance(visibility, str):
            raise TypeError("visibility must be a string")
        if visibility not in VISIBILITIES:
            raise ValueError(f"visibility must be one of {', '.join(VISIBILITIES)}")
        known = self._visibility.get(repo)
        if known is not None and known != visibility:
            raise ValueError(f"repo {repo!r} is already registered as a {known}")
        self._visibility[repo] = visibility

    def set_wave_budget(self, repo: str, wave: int, budget: int) -> None:
        """Cap committed exposure for ``repo`` in ``wave`` at ``budget``.

        Raises ValueError when the wave already commits more than ``budget``.
        """
        self._require_repo(repo)
        wave = _require_wave(wave)
        budget = _require_amount(budget, "budget")
        committed = self._committed(repo, wave)
        if committed > budget:
            raise ValueError(
                f"budget {budget} is below committed spend {committed} "
                f"for {repo!r} wave {wave}"
            )
        self._budgets[(repo, wave)] = budget

    def quote(self, job_id: str, repo: str, wave: int, ceiling: int) -> WaveJob:
        """Record an open job with a quoted ``ceiling`` and return it."""
        _require_text(job_id, "job_id")
        self._require_repo(repo)
        wave = _require_wave(wave)
        ceiling = _require_amount(ceiling, "ceiling")
        if job_id in self._jobs:
            raise ValueError(f"job {job_id!r} is already quoted")
        budget = self._budgets.get((repo, wave))
        if budget is not None:
            committed = self._committed(repo, wave)
            if committed + ceiling > budget:
                raise ValueError(
                    f"ceiling {ceiling} exceeds remaining budget "
                    f"{budget - committed} for {repo!r} wave {wave}"
                )
        job = WaveJob(job_id=job_id, repo=repo, wave=wave, ceiling=ceiling)
        self._jobs[job_id] = job
        return job

    def accept(self, job_id: str, amount: int) -> WaveJob:
        """Settle an open job for ``amount`` (at most its quoted ceiling)."""
        job = self._open_job(job_id)
        amount = _require_amount(amount, "amount")
        if amount > job.ceiling:
            raise ValueError(
                f"settlement {amount} exceeds quoted ceiling {job.ceiling} "
                f"for job {job_id!r}"
            )
        settled = WaveJob(job.job_id, job.repo, job.wave, job.ceiling, ACCEPTED, amount)
        self._jobs[job_id] = settled
        return settled

    def reject(self, job_id: str) -> WaveJob:
        """Close an open job at zero cost, releasing its whole ceiling."""
        job = self._open_job(job_id)
        rejected = WaveJob(job.job_id, job.repo, job.wave, job.ceiling, REJECTED, 0)
        self._jobs[job_id] = rejected
        return rejected

    def job(self, job_id: str) -> WaveJob:
        """Return the current state of ``job_id``; raises KeyError if unknown."""
        _require_text(job_id, "job_id")
        if job_id not in self._jobs:
            raise KeyError(f"unknown job {job_id!r}")
        return self._jobs[job_id]

    def summary(self) -> dict[str, Any]:
        """Return per-repo, per-wave totals plus grand totals.

        Shape::

            {
                "repos": [
                    {
                        "repo": "...",
                        "visibility": "public repo",
                        "waves": [{"wave": 1, "budget": None, ...totals}],
                        "totals": {...},
                    },
                ],
                "totals": {...},
            }

        Registered repositories without jobs are listed with no waves.
        """
        grand = _empty_totals()
        repos = []
        for repo in sorted(self._visibility):
            repo_totals = _empty_totals()
            waves: dict[int, dict[str, int]] = {}
            for job in self._jobs.values():
                if job.repo != repo:
                    continue
                _add_job(waves.setdefault(job.wave, _empty_totals()), job)
                _add_job(repo_totals, job)
                _add_job(grand, job)
            for name, wave in self._budgets:
                if name == repo:
                    waves.setdefault(wave, _empty_totals())
            repos.append(
                {
                    "repo": repo,
                    "visibility": self._visibility[repo],
                    "waves": [
                        {
                            "wave": wave,
                            "budget": self._budgets.get((repo, wave)),
                            **waves[wave],
                        }
                        for wave in sorted(waves)
                    ],
                    "totals": repo_totals,
                }
            )
        return {"repos": repos, "totals": grand}

    def render_report(self) -> str:
        """Render the summary as plain text signed by ``SIGN_OFF``."""
        lines = ["Partner wave spend report", ""]
        data = self.summary()
        for entry in data["repos"]:
            lines.append(f"{entry['repo']} ({entry['visibility']})")
            for wave in entry["waves"]:
                budget = "none" if wave["budget"] is None else str(wave["budget"])
                lines.append(
                    f"  wave {wave['wave']}: quoted {wave['quoted_ceiling']}, "
                    f"settled {wave['settled']}, open {wave['open_ceiling']}, "
                    f"accepted {wave['accepted_count']}, "
                    f"rejected {wave['rejected_count']}, budget {budget}"
                )
        totals = data["totals"]
        lines.extend(
            [
                "",
                f"Total quoted {totals['quoted_ceiling']}, settled {totals['settled']}, "
                f"open {totals['open_ceiling']}",
                "",
                f"-- {SIGN_OFF}",
            ]
        )
        return "\n".join(lines) + "\n"

    def _require_repo(self, repo: str) -> str:
        _require_text(repo, "repo")
        if repo not in self._visibility:
            raise KeyError(f"unregistered repo {repo!r}")
        return repo

    def _open_job(self, job_id: str) -> WaveJob:
        job = self.job(job_id)
        if job.status != OPEN:
            raise ValueError(f"job {job_id!r} is already {job.status}")
        return job

    def _committed(self, repo: str, wave: int) -> int:
        """Settled spend plus open ceilings for ``repo`` in ``wave``."""
        return sum(
            job.ceiling if job.status == OPEN else job.settled
            for job in self._jobs.values()
            if job.repo == repo and job.wave == wave
        )
