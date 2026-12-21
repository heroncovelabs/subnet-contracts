"""Step assertions for Bitts / SN114 browser run traces.

A run trace is a JSON object (text, bytes or an already-decoded mapping)::

    {"run_id": "run-1",
     "steps": [{"step_id": "login",
                "http_status": 200,
                "selectors": ["#app", "form.login"],
                "console": [{"level": "error", "message": "boom"}]}]}

``selectors`` lists the DOM selectors observed on the page after the step and
``console`` lists the console entries it emitted; both default to empty.

:func:`evaluate_trace` checks each :class:`StepAssertion` against the matching
trace step and returns a :class:`TraceReport`.  Three invariants are checked:

* ``status`` -- the step's HTTP status is one of the expected codes (any 2xx
  when no codes are given);
* ``selector`` -- every required DOM selector is present;
* ``console`` -- the step emitted zero ``error`` console entries, unless the
  assertion explicitly allows them.

An assertion whose step is absent from the trace fails with ``missing_step``.
Failures are reported in a fixed order so reports are deterministic and safe
to compare between public repo and private repo runs.  Malformed traces or
assertions raise ``TypeError`` or ``ValueError``.  The module uses only the
standard library.
"""
from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

__all__ = [
    "AssertionFailure",
    "StepAssertion",
    "StepResult",
    "TraceReport",
    "TraceStep",
    "evaluate_trace",
    "parse_trace",
]

_ERROR_LEVEL = "error"


@dataclass(frozen=True)
class TraceStep:
    """One recorded browser step from a run trace."""

    step_id: str
    http_status: int
    selectors: frozenset[str]
    console_errors: tuple[str, ...]


@dataclass(frozen=True)
class StepAssertion:
    """Expectations for a single step; ``expected_status`` empty means any 2xx."""

    step_id: str
    expected_status: tuple[int, ...] = ()
    required_selectors: tuple[str, ...] = ()
    allow_console_errors: bool = False

    def __post_init__(self) -> None:
        _require_text("step_id", self.step_id)
        if not isinstance(self.expected_status, tuple):
            raise TypeError("expected_status must be a tuple of ints")
        for code in self.expected_status:
            _require_status("expected_status", code)
        if not isinstance(self.required_selectors, tuple):
            raise TypeError("required_selectors must be a tuple of str")
        for selector in self.required_selectors:
            _require_text("required_selectors", selector)
        if not isinstance(self.allow_console_errors, bool):
            raise TypeError("allow_console_errors must be a bool")

    def status_ok(self, status: int) -> bool:
        if self.expected_status:
            return status in self.expected_status
        return 200 <= status <= 299


@dataclass(frozen=True)
class AssertionFailure:
    """A single failed invariant: ``kind`` is a stable code, ``detail`` is prose."""

    kind: str
    detail: str


@dataclass(frozen=True)
class StepResult:
    step_id: str
    failures: tuple[AssertionFailure, ...]

    @property
    def passed(self) -> bool:
        return not self.failures


@dataclass(frozen=True)
class TraceReport:
    run_id: str
    results: tuple[StepResult, ...]

    @property
    def passed(self) -> bool:
        return all(result.passed for result in self.results)

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serialisable summary of the report."""
        return {
            "run_id": self.run_id,
            "passed": self.passed,
            "steps": [
                {
                    "step_id": result.step_id,
                    "passed": result.passed,
                    "failures": [
                        {"kind": failure.kind, "detail": failure.detail}
                        for failure in result.failures
                    ],
                }
                for result in self.results
            ],
        }


def _require_text(name: str, value: Any) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{name} must be a str")
    if not value.strip():
        raise ValueError(f"{name} must be a non-empty string")
    return value


def _require_status(name: str, value: Any) -> int:
    # bool is a subclass of int but never a meaningful HTTP status.
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an int HTTP status")
    if not 100 <= value <= 599:
        raise ValueError(f"{name} must be between 100 and 599, got {value}")
    return value


def _require_list(name: str, value: Any) -> list[Any]:
    if not isinstance(value, list):
        raise TypeError(f"{name} must be a list")
    return value


def _parse_console_errors(step_id: str, entries: Any) -> tuple[str, ...]:
    errors: list[str] = []
    for entry in _require_list(f"step {step_id!r} console", entries):
        if not isinstance(entry, Mapping):
            raise TypeError(f"step {step_id!r} console entries must be objects")
        level = _require_text(f"step {step_id!r} console level", entry.get("level"))
        message = entry.get("message", "")
        if not isinstance(message, str):
            raise TypeError(f"step {step_id!r} console message must be a str")
        if level.strip().lower() == _ERROR_LEVEL:
            errors.append(message)
    return tuple(errors)


def _parse_step(raw: Any) -> TraceStep:
    if not isinstance(raw, Mapping):
        raise TypeError("each trace step must be an object")
    step_id = _require_text("step_id", raw.get("step_id"))
    status = _require_status(f"step {step_id!r} http_status", raw.get("http_status"))
    selectors = _require_list(f"step {step_id!r} selectors", raw.get("selectors", []))
    for selector in selectors:
        _require_text(f"step {step_id!r} selectors", selector)
    console_errors = _parse_console_errors(step_id, raw.get("console", []))
    return TraceStep(step_id, status, frozenset(selectors), console_errors)


def parse_trace(source: str | bytes | Mapping[str, Any]) -> tuple[str, dict[str, TraceStep]]:
    """Parse a run trace into ``(run_id, {step_id: TraceStep})``.

    Raises ``ValueError`` for invalid JSON, duplicate step ids or bad values and
    ``TypeError`` for wrongly typed fields.
    """
    if isinstance(source, (str, bytes, bytearray)):
        try:
            data = json.loads(source)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"trace is not valid JSON: {exc}") from None
    else:
        data = source
    if not isinstance(data, Mapping):
        raise TypeError("trace must be a JSON object")
    run_id = _require_text("run_id", data.get("run_id"))
    steps: dict[str, TraceStep] = {}
    for raw in _require_list("steps", data.get("steps")):
        step = _parse_step(raw)
        if step.step_id in steps:
            raise ValueError(f"duplicate step_id {step.step_id!r} in trace")
        steps[step.step_id] = step
    return run_id, steps


def _check_step(assertion: StepAssertion, step: TraceStep | None) -> StepResult:
    if step is None:
        missing = AssertionFailure("missing_step", f"step {assertion.step_id!r} not in trace")
        return StepResult(assertion.step_id, (missing,))
    failures: list[AssertionFailure] = []
    if not assertion.status_ok(step.http_status):
        expected = list(assertion.expected_status) or "2xx"
        failures.append(
            AssertionFailure("status", f"expected {expected}, got {step.http_status}")
        )
    for selector in assertion.required_selectors:
        if selector not in step.selectors:
            failures.append(AssertionFailure("selector", f"missing selector {selector!r}"))
    if step.console_errors and not assertion.allow_console_errors:
        failures.append(
            AssertionFailure("console", f"{len(step.console_errors)} console error(s)")
        )
    return StepResult(assertion.step_id, tuple(failures))


def evaluate_trace(
    trace: str | bytes | Mapping[str, Any],
    assertions: Iterable[StepAssertion],
) -> TraceReport:
    """Evaluate ``assertions`` (in the given order) against a run trace."""
    run_id, steps = parse_trace(trace)
    seen: set[str] = set()
    results: list[StepResult] = []
    for assertion in assertions:
        if not isinstance(assertion, StepAssertion):
            raise TypeError("assertions must be StepAssertion instances")
        if assertion.step_id in seen:
            raise ValueError(f"duplicate assertion for step {assertion.step_id!r}")
        seen.add(assertion.step_id)
        results.append(_check_step(assertion, steps.get(assertion.step_id)))
    if not results:
        raise ValueError("at least one assertion is required")
    return TraceReport(run_id, tuple(results))
