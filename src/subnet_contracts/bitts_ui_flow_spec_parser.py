"""Bitts (SN114) browser interaction flow spec parser.

A flow spec describes one scripted browser session that a Graded run replays
against a public repo or private repo preview build. The parser validates the
spec before any browser is launched so that every replay is reproducible:

- ``spec_id`` (str, required): stable identifier, ``[a-z0-9][a-z0-9._-]*``.
- ``viewport`` (str, required): one of the names in ``VIEWPORT_PRESETS``.
- ``steps`` (list, required): ordered step mappings. The first step must be a
  ``navigate`` and at least one step must be an assertion.

Route targets are same-origin absolute paths (``/docs?tab=api``): no scheme,
host, ``//`` prefix, ``..`` segment, fragment, backslash or whitespace.

Assertions are deterministic: they compare against exact literal values, and
no string field may carry a template placeholder (``{{...}}`` or ``${...}``)
that would be resolved at replay time.

All problems are collected and raised together in a single
:class:`FlowSpecError`, ordered by their position in the spec.
"""
from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Optional, Union

PARSER_VERSION = "bitts.ui-flow-spec.v1"
MAX_STEPS = 200
MAX_SELECTOR_LENGTH = 512
MAX_TIMEOUT_MS = 30_000


@dataclass(frozen=True)
class Viewport:
    name: str
    width: int
    height: int


VIEWPORT_PRESETS: Mapping[str, Viewport] = {
    "desktop": Viewport("desktop", 1920, 1080),
    "laptop": Viewport("laptop", 1366, 768),
    "tablet": Viewport("tablet", 768, 1024),
    "mobile": Viewport("mobile", 390, 844),
}

ASSERTION_ACTIONS = frozenset({
    "assert_text",
    "assert_visible",
    "assert_url",
    "assert_title",
    "assert_count",
})

# Required fields per action; every step may also carry ``action`` itself.
_ACTION_FIELDS: dict[str, frozenset[str]] = {
    "navigate": frozenset({"route"}),
    "click": frozenset({"selector"}),
    "fill": frozenset({"selector", "value"}),
    "press": frozenset({"selector", "key"}),
    "wait_for": frozenset({"selector", "timeout_ms"}),
    "assert_text": frozenset({"selector", "expected"}),
    "assert_visible": frozenset({"selector"}),
    "assert_url": frozenset({"route"}),
    "assert_title": frozenset({"expected"}),
    "assert_count": frozenset({"selector", "expected"}),
}

SPEC_KEYS = frozenset({"spec_id", "viewport", "steps"})

_SPEC_ID_RE = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
_PLACEHOLDER_RE = re.compile(r"\{\{|\$\{")


@dataclass(frozen=True)
class FlowStep:
    index: int
    action: str
    route: Optional[str] = None
    selector: Optional[str] = None
    value: Optional[str] = None
    key: Optional[str] = None
    expected: Optional[Union[str, int]] = None
    timeout_ms: Optional[int] = None

    @property
    def is_assertion(self) -> bool:
        return self.action in ASSERTION_ACTIONS


@dataclass(frozen=True)
class FlowSpec:
    spec_id: str
    viewport: Viewport
    steps: tuple[FlowStep, ...]
    parser_version: str = PARSER_VERSION

    @property
    def assertion_count(self) -> int:
        return sum(1 for step in self.steps if step.is_assertion)


class FlowSpecError(ValueError):
    """Raised when a flow spec is invalid; ``issues`` lists every problem found."""

    def __init__(self, issues: list[str]) -> None:
        self.issues: tuple[str, ...] = tuple(issues)
        super().__init__("invalid flow spec: " + "; ".join(self.issues))


def validate_route(route: Any) -> Optional[str]:
    """Return a reason the route target is invalid, or ``None`` if it is valid."""
    if not isinstance(route, str) or not route:
        return "must be a non-empty string"
    if not route.startswith("/") or route.startswith("//"):
        return "must be a same-origin absolute path starting with a single '/'"
    if any(ch.isspace() for ch in route) or "\\" in route:
        return "must not contain whitespace or backslashes"
    if "#" in route:
        return "must not contain a fragment"
    path = route.split("?", 1)[0]
    if ".." in path.split("/"):
        return "must not contain '..' segments"
    if _PLACEHOLDER_RE.search(route):
        return "must not contain template placeholders"
    return None


def _check_text(value: Any, where: str, issues: list[str], *, allow_empty: bool = False) -> bool:
    if not isinstance(value, str):
        issues.append(f"{where} must be a string")
        return False
    if not allow_empty and not value.strip():
        issues.append(f"{where} must be a non-empty string")
        return False
    if _PLACEHOLDER_RE.search(value):
        issues.append(f"{where} must not contain template placeholders")
        return False
    return True


def _check_selector(value: Any, where: str, issues: list[str]) -> bool:
    if not _check_text(value, where, issues):
        return False
    if value != value.strip():
        issues.append(f"{where} must not have leading or trailing whitespace")
        return False
    if len(value) > MAX_SELECTOR_LENGTH:
        issues.append(f"{where} must be at most {MAX_SELECTOR_LENGTH} characters")
        return False
    return True


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _parse_step(index: int, raw: Any, issues: list[str]) -> Optional[FlowStep]:
    where = f"steps[{index}]"
    if not isinstance(raw, Mapping):
        issues.append(f"{where} must be a mapping")
        return None
    action = raw.get("action")
    if not isinstance(action, str) or action not in _ACTION_FIELDS:
        issues.append(f"{where}.action must be one of {sorted(_ACTION_FIELDS)}")
        return None

    required = _ACTION_FIELDS[action]
    start = len(issues)
    unknown = sorted(str(key) for key in raw if key != "action" and key not in required)
    if unknown:
        issues.append(f"{where} has unexpected fields for {action}: {unknown}")
    missing = sorted(required - set(raw))
    if missing:
        issues.append(f"{where} is missing fields for {action}: {missing}")

    fields: dict[str, Any] = {}
    for name in sorted(required & set(raw)):
        value = raw[name]
        field_where = f"{where}.{name}"
        if name == "route":
            reason = validate_route(value)
            if reason is not None:
                issues.append(f"{field_where} {reason}")
        elif name == "selector":
            _check_selector(value, field_where, issues)
        elif name == "value":
            _check_text(value, field_where, issues, allow_empty=True)
        elif name == "key":
            _check_text(value, field_where, issues)
        elif name == "timeout_ms":
            if not _is_int(value) or not 1 <= value <= MAX_TIMEOUT_MS:
                issues.append(f"{field_where} must be an integer in [1, {MAX_TIMEOUT_MS}]")
        elif name == "expected":
            if action == "assert_count":
                if not _is_int(value) or value < 0:
                    issues.append(f"{field_where} must be a non-negative integer")
            else:
                _check_text(value, field_where, issues, allow_empty=True)
        fields[name] = value

    if len(issues) != start:
        return None
    return FlowStep(index=index, action=action, **fields)


def parse_flow_spec(spec: Union[Mapping[str, Any], str]) -> FlowSpec:
    """Validate a flow spec mapping (or its JSON text) and return a :class:`FlowSpec`."""
    if isinstance(spec, str):
        try:
            spec = json.loads(spec)
        except json.JSONDecodeError as exc:
            raise FlowSpecError([f"spec is not valid JSON: {exc.msg}"]) from None
    if not isinstance(spec, Mapping):
        raise FlowSpecError(["spec must be a mapping"])

    issues: list[str] = []
    unknown = sorted(str(key) for key in spec if key not in SPEC_KEYS)
    if unknown:
        issues.append(f"spec has unexpected fields: {unknown}")

    spec_id = spec.get("spec_id")
    if not isinstance(spec_id, str) or not _SPEC_ID_RE.fullmatch(spec_id):
        issues.append("spec_id must match [a-z0-9][a-z0-9._-]* (at most 64 characters)")

    viewport_name = spec.get("viewport")
    viewport = VIEWPORT_PRESETS.get(viewport_name) if isinstance(viewport_name, str) else None
    if viewport is None:
        issues.append(f"viewport must be one of {sorted(VIEWPORT_PRESETS)}")

    raw_steps = spec.get("steps")
    steps: list[FlowStep] = []
    if not isinstance(raw_steps, list) or not raw_steps:
        issues.append("steps must be a non-empty list")
    elif len(raw_steps) > MAX_STEPS:
        issues.append(f"steps must contain at most {MAX_STEPS} entries")
    else:
        for index, raw in enumerate(raw_steps):
            step = _parse_step(index, raw, issues)
            if step is not None:
                steps.append(step)
        first = raw_steps[0]
        if not isinstance(first, Mapping) or first.get("action") != "navigate":
            issues.append("steps[0] must be a navigate step")
        if not any(isinstance(raw, Mapping) and raw.get("action") in ASSERTION_ACTIONS
                   for raw in raw_steps):
            issues.append("steps must include at least one assertion step")

    if issues:
        raise FlowSpecError(issues)
    assert viewport is not None and isinstance(spec_id, str)
    return FlowSpec(spec_id=spec_id, viewport=viewport, steps=tuple(steps))
