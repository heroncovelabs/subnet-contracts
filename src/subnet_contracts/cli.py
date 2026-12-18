"""Command-line interface for envelopes, governance diffs and reports.

Subcommands:

* ``validate-envelope ENVELOPE PAYLOAD`` checks a payload file against a JSON
  artifact envelope.
* ``diff-governance BEFORE AFTER`` compares two JSON source snapshots and
  prints the deterministic diff as JSON.
* ``render-report DIFF`` renders a diff (and an optional accessibility input)
  as JSON, HTML or Atom.

Exit codes: ``0`` success (valid envelope, no governance changes, report
written), ``1`` negative result (envelope mismatch, governance changes found)
and ``2`` usage or input errors.

Only the Python standard library is used.
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import sys
from pathlib import Path
from typing import Any, Optional, Sequence

from .accessibility_index import compute_accessibility_profile
from .envelope import ArtifactEnvelope, verify_payload
from .governance_diff import SourceSnapshot, diff_snapshots
from .report_html import (
    _normalize_diff,
    render_governance_atom,
    render_governance_html,
)

__all__ = ["main"]

EXIT_OK = 0
EXIT_FAILURE = 1
EXIT_ERROR = 2

_PROG = "subnet-contracts"
_ENVELOPE_SCHEMA = "subnet.artifact-envelope.v1"
_SNAPSHOT_FIELDS = ("source_url", "retrieved_at", "record_id", "body_sha256", "items")


def _dumps(value: Any) -> str:
    return json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n"


def _load_json(path: str) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"{path}: invalid JSON: {exc.msg}") from None


def _load_object(path: str, fields: Sequence[str]) -> dict:
    data = _load_json(path)
    if not isinstance(data, dict):
        raise ValueError(f"{path}: must contain a JSON object")
    missing = [field for field in fields if field not in data]
    if missing:
        raise ValueError(f"{path}: missing fields: {', '.join(missing)}")
    unknown = sorted(set(data) - set(fields))
    if unknown:
        raise ValueError(f"{path}: unknown fields: {', '.join(unknown)}")
    return data


def _load_envelope(path: str) -> ArtifactEnvelope:
    fields = [field.name for field in dataclasses.fields(ArtifactEnvelope)]
    data = _load_object(path, fields)
    for field in fields:
        expected = int if field == "size_bytes" else str
        value = data[field]
        if isinstance(value, bool) or not isinstance(value, expected):
            raise ValueError(f"{path}: {field} must be of type {expected.__name__}")
    if data["schema_version"] != _ENVELOPE_SCHEMA:
        raise ValueError(f"{path}: unsupported schema_version {data['schema_version']!r}")
    return ArtifactEnvelope(**data)


def _load_snapshot(path: str) -> SourceSnapshot:
    return SourceSnapshot(**_load_object(path, _SNAPSHOT_FIELDS))


def _load_profile(path: Optional[str]) -> Any:
    if path is None:
        return None
    data = _load_object(path, ("jurisdiction_id", "jurisdiction_kind", "observations"))
    if not isinstance(data["observations"], list):
        raise ValueError(f"{path}: observations must be a list")
    return compute_accessibility_profile(
        data["jurisdiction_id"], data["jurisdiction_kind"], data["observations"]
    )


def _emit(text: str, output: Optional[str]) -> None:
    if output is None:
        sys.stdout.write(text)
    else:
        Path(output).write_text(text, encoding="utf-8")


def _validate_envelope(args: argparse.Namespace) -> int:
    envelope = _load_envelope(args.envelope)
    payload = Path(args.payload).read_bytes()
    valid = verify_payload(envelope, payload)
    _emit(_dumps({"valid": valid, "sha256": envelope.sha256,
                  "size_bytes": envelope.size_bytes}), None)
    return EXIT_OK if valid else EXIT_FAILURE


def _diff_governance(args: argparse.Namespace) -> int:
    result = diff_snapshots(
        _load_snapshot(args.before),
        _load_snapshot(args.after),
        incomplete_fetch=args.incomplete_fetch,
    )
    _emit(_dumps(result), None)
    return EXIT_FAILURE if result["changes"] else EXIT_OK


def _render_report(args: argparse.Namespace) -> int:
    diff = _load_json(args.diff)
    profile = _load_profile(args.accessibility)
    if args.format == "json":
        report = {
            "diff": _normalize_diff(diff),
            "accessibility": None if profile is None else dataclasses.asdict(profile),
        }
        text = _dumps(report)
    else:
        render = render_governance_html if args.format == "html" else render_governance_atom
        options = {} if args.title is None else {"title": args.title}
        text = render(diff, profile, **options) + "\n"
    _emit(text, args.output)
    return EXIT_OK


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=_PROG, description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)

    envelope = commands.add_parser(
        "validate-envelope", help="verify a payload against an artifact envelope"
    )
    envelope.add_argument("envelope", help="JSON artifact envelope")
    envelope.add_argument("payload", help="payload file to verify")
    envelope.set_defaults(handler=_validate_envelope)

    diff = commands.add_parser(
        "diff-governance", help="diff two governance source snapshots"
    )
    diff.add_argument("before", help="JSON snapshot of the earlier fetch")
    diff.add_argument("after", help="JSON snapshot of the later fetch")
    diff.add_argument(
        "--incomplete-fetch",
        action="store_true",
        help="suppress removals because the later fetch is incomplete",
    )
    diff.set_defaults(handler=_diff_governance)

    report = commands.add_parser(
        "render-report", help="render a governance diff report"
    )
    report.add_argument("diff", help="JSON diff produced by diff-governance")
    report.add_argument(
        "--accessibility",
        metavar="FILE",
        help="JSON object with jurisdiction_id, jurisdiction_kind and observations",
    )
    report.add_argument("--format", choices=("json", "html", "atom"), default="html")
    report.add_argument("--title", help="report title (html and atom only)")
    report.add_argument("--output", metavar="FILE", help="write to FILE instead of stdout")
    report.set_defaults(handler=_render_report)
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Run the CLI and return a process exit code (0, 1 or 2)."""
    try:
        args = _parser().parse_args(argv)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else EXIT_ERROR
    try:
        return args.handler(args)
    except (OSError, ValueError, TypeError) as exc:
        print(f"{_PROG}: error: {exc}", file=sys.stderr)
        return EXIT_ERROR


if __name__ == "__main__":
    raise SystemExit(main())
