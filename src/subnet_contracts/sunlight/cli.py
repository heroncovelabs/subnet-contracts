"""Command-line interface for Sunlight on Government public-record checks.

Subcommands:

* ``list-pilots`` lists the public-record pilot programs, either the built-in
  registry or one read from ``--registry FILE``.
* ``diff-agenda BEFORE AFTER`` compares two published agenda snapshots of the
  same public body item by item.
* ``check-ruleclock RULES --as-of DATE`` measures the public comment period of
  each proposed rule against a minimum number of days.
* ``render-digest`` summarises ``diff-agenda --json`` and
  ``check-ruleclock --json`` outputs as counts.

Every subcommand prints plain text by default and sorted JSON with ``--json``.
Output only measures the records: it contains counts, identifiers and dates,
never commentary.

Exit codes: ``0`` success (pilots listed, agendas identical, all comment
periods meet the minimum, digest rendered), ``1`` negative result (empty
registry, agenda changes found, a comment period below the minimum) and ``2``
usage or input errors.

Only the Python standard library is used.
"""
from __future__ import annotations

import argparse
import datetime
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

__all__ = ["main", "PILOTS"]

EXIT_OK = 0
EXIT_FAILURE = 1
EXIT_ERROR = 2

_PROG = "sunlight"
_PILOT_FIELDS = ("pilot_id", "jurisdiction_kind", "record_type", "description")
_DEFAULT_MIN_DAYS = 30

PILOTS = (
    {
        "pilot_id": "county-board-minutes",
        "jurisdiction_kind": "county",
        "record_type": "minutes",
        "description": "Approved minutes of county board meetings",
    },
    {
        "pilot_id": "municipal-council-agendas",
        "jurisdiction_kind": "municipal",
        "record_type": "agenda",
        "description": "Published agendas of municipal council meetings",
    },
    {
        "pilot_id": "state-rulemaking-notices",
        "jurisdiction_kind": "state",
        "record_type": "rule",
        "description": "Proposed rule notices and public comment periods",
    },
)


def _dumps(value: Any) -> str:
    return json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n"


def _load_json(path: str) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"{path}: invalid JSON: {exc.msg}") from None


def _require_object(value: Any, where: str, fields: Sequence[str]) -> Dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"{where}: must be a JSON object")
    missing = [field for field in fields if field not in value]
    if missing:
        raise ValueError(f"{where}: missing fields: {', '.join(missing)}")
    return value


def _require_str(value: Any, where: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{where}: must be a non-empty string")
    return value


def _require_list(value: Any, where: str) -> List[Any]:
    if not isinstance(value, list):
        raise ValueError(f"{where}: must be a list")
    return value


def _require_count(value: Any, where: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{where}: must be a non-negative integer")
    return value


def _parse_date(value: Any, where: str) -> datetime.date:
    try:
        return datetime.date.fromisoformat(_require_str(value, where))
    except ValueError:
        raise ValueError(f"{where}: must be an ISO date (YYYY-MM-DD)") from None


def _index_by_id(records: List[Any], key: str, where: str) -> Dict[str, Dict[str, Any]]:
    indexed: Dict[str, Dict[str, Any]] = {}
    for position, record in enumerate(records):
        label = f"{where}[{position}]"
        record = _require_object(record, label, (key,))
        record_id = _require_str(record[key], f"{label}.{key}")
        if record_id in indexed:
            raise ValueError(f"{where}: duplicate {key} {record_id!r}")
        indexed[record_id] = record
    return indexed


# list-pilots


def _load_pilots(path: Optional[str]) -> List[Dict[str, str]]:
    if path is None:
        return [dict(pilot) for pilot in PILOTS]
    data = _require_object(_load_json(path), path, ("pilots",))
    pilots = _index_by_id(_require_list(data["pilots"], f"{path}: pilots"),
                          "pilot_id", f"{path}: pilots")
    result = []
    for pilot_id, pilot in pilots.items():
        where = f"{path}: pilot {pilot_id!r}"
        _require_object(pilot, where, _PILOT_FIELDS)
        result.append({field: _require_str(pilot[field], f"{where}.{field}")
                       for field in _PILOT_FIELDS})
    return result


def _list_pilots(args: argparse.Namespace) -> int:
    pilots = _load_pilots(args.registry)
    if args.kind is not None:
        pilots = [pilot for pilot in pilots if pilot["jurisdiction_kind"] == args.kind]
    pilots.sort(key=lambda pilot: pilot["pilot_id"])
    if args.json:
        sys.stdout.write(_dumps({"count": len(pilots), "pilots": pilots}))
    else:
        for pilot in pilots:
            sys.stdout.write("\t".join(pilot[field] for field in _PILOT_FIELDS) + "\n")
        sys.stdout.write(f"{len(pilots)} pilot(s)\n")
    return EXIT_OK if pilots else EXIT_FAILURE


# diff-agenda


def _load_agenda(path: str) -> Dict[str, Any]:
    data = _require_object(_load_json(path), path, ("body_id", "meeting_date", "items"))
    return {
        "body_id": _require_str(data["body_id"], f"{path}: body_id"),
        "meeting_date": _parse_date(data["meeting_date"], f"{path}: meeting_date").isoformat(),
        "items": _index_by_id(_require_list(data["items"], f"{path}: items"),
                              "item_id", f"{path}: items"),
    }


def diff_agendas(before: Dict[str, Any], after: Dict[str, Any]) -> Dict[str, Any]:
    """Compare two loaded agendas of the same body by ``item_id``."""
    if before["body_id"] != after["body_id"]:
        raise ValueError(
            f"agendas belong to different bodies: {before['body_id']!r} and {after['body_id']!r}"
        )
    old, new = before["items"], after["items"]
    changed = []
    unchanged = 0
    for item_id in sorted(set(old) & set(new)):
        fields = sorted(
            field for field in set(old[item_id]) | set(new[item_id])
            if old[item_id].get(field) != new[item_id].get(field)
        )
        if fields:
            changed.append({"item_id": item_id, "fields": fields})
        else:
            unchanged += 1
    return {
        "body_id": before["body_id"],
        "before_date": before["meeting_date"],
        "after_date": after["meeting_date"],
        "added": sorted(set(new) - set(old)),
        "removed": sorted(set(old) - set(new)),
        "changed": changed,
        "unchanged_count": unchanged,
    }


def _diff_agenda(args: argparse.Namespace) -> int:
    diff = diff_agendas(_load_agenda(args.before), _load_agenda(args.after))
    if args.json:
        sys.stdout.write(_dumps(diff))
    else:
        lines = [f"body {diff['body_id']}: {diff['before_date']} -> {diff['after_date']}"]
        lines += [f"added\t{item_id}" for item_id in diff["added"]]
        lines += [f"removed\t{item_id}" for item_id in diff["removed"]]
        lines += [f"changed\t{entry['item_id']}\t{','.join(entry['fields'])}"
                  for entry in diff["changed"]]
        lines.append(f"{len(diff['added'])} added, {len(diff['removed'])} removed, "
                     f"{len(diff['changed'])} changed, {diff['unchanged_count']} unchanged")
        sys.stdout.write("\n".join(lines) + "\n")
    changes = diff["added"] or diff["removed"] or diff["changed"]
    return EXIT_FAILURE if changes else EXIT_OK


# check-ruleclock


def check_ruleclock(rules: List[Any], as_of: datetime.date, min_days: int) -> Dict[str, Any]:
    """Measure each rule's comment period and its status on ``as_of``."""
    results = []
    for rule_id, rule in sorted(_index_by_id(rules, "rule_id", "rules").items()):
        where = f"rule {rule_id!r}"
        _require_object(rule, where, ("published", "comment_close"))
        published = _parse_date(rule["published"], f"{where}.published")
        close = _parse_date(rule["comment_close"], f"{where}.comment_close")
        if close < published:
            raise ValueError(f"{where}: comment_close is before published")
        if as_of < published:
            status = "upcoming"
        elif as_of <= close:
            status = "open"
        else:
            status = "closed"
        period = (close - published).days
        results.append({
            "rule_id": rule_id,
            "published": published.isoformat(),
            "comment_close": close.isoformat(),
            "period_days": period,
            "days_remaining": max((close - as_of).days, 0),
            "status": status,
            "meets_minimum": period >= min_days,
        })
    return {"as_of": as_of.isoformat(), "min_days": min_days, "rules": results}


def _check_ruleclock(args: argparse.Namespace) -> int:
    as_of = _parse_date(args.as_of, "--as-of")
    if args.min_days < 0:
        raise ValueError("--min-days must be non-negative")
    data = _require_object(_load_json(args.rules), args.rules, ("rules",))
    report = check_ruleclock(_require_list(data["rules"], f"{args.rules}: rules"),
                             as_of, args.min_days)
    below = [rule for rule in report["rules"] if not rule["meets_minimum"]]
    if args.json:
        sys.stdout.write(_dumps(report))
    else:
        lines = [f"as of {report['as_of']} (minimum {report['min_days']} days)"]
        lines += [
            f"{rule['rule_id']}\t{rule['status']}\t{rule['period_days']}d period\t"
            f"{rule['days_remaining']}d remaining\t"
            f"{'meets minimum' if rule['meets_minimum'] else 'below minimum'}"
            for rule in report["rules"]
        ]
        lines.append(f"{len(report['rules'])} rule(s), {len(below)} below minimum")
        sys.stdout.write("\n".join(lines) + "\n")
    return EXIT_FAILURE if below else EXIT_OK


# render-digest


def _agenda_summary(path: str) -> Dict[str, Any]:
    data = _require_object(_load_json(path), path, (
        "body_id", "before_date", "after_date", "added", "removed", "changed",
        "unchanged_count"))
    return {
        "body_id": _require_str(data["body_id"], f"{path}: body_id"),
        "before_date": _require_str(data["before_date"], f"{path}: before_date"),
        "after_date": _require_str(data["after_date"], f"{path}: after_date"),
        "added": len(_require_list(data["added"], f"{path}: added")),
        "removed": len(_require_list(data["removed"], f"{path}: removed")),
        "changed": len(_require_list(data["changed"], f"{path}: changed")),
        "unchanged": _require_count(data["unchanged_count"], f"{path}: unchanged_count"),
    }


def _ruleclock_summary(path: str) -> Dict[str, Any]:
    data = _require_object(_load_json(path), path, ("as_of", "min_days", "rules"))
    rules = _require_list(data["rules"], f"{path}: rules")
    statuses = {"upcoming": 0, "open": 0, "closed": 0}
    below = 0
    for position, rule in enumerate(rules):
        where = f"{path}: rules[{position}]"
        rule = _require_object(rule, where, ("status", "meets_minimum"))
        if rule["status"] not in statuses:
            raise ValueError(f"{where}.status: unknown status {rule['status']!r}")
        if not isinstance(rule["meets_minimum"], bool):
            raise ValueError(f"{where}.meets_minimum: must be a boolean")
        statuses[rule["status"]] += 1
        below += not rule["meets_minimum"]
    return {
        "as_of": _require_str(data["as_of"], f"{path}: as_of"),
        "min_days": _require_count(data["min_days"], f"{path}: min_days"),
        "rules": len(rules),
        **statuses,
        "below_minimum": below,
    }


def _render_digest(args: argparse.Namespace) -> int:
    if args.agenda is None and args.ruleclock is None:
        raise ValueError("render-digest needs --agenda and/or --ruleclock")
    agenda = None if args.agenda is None else _agenda_summary(args.agenda)
    ruleclock = None if args.ruleclock is None else _ruleclock_summary(args.ruleclock)
    if args.json:
        sys.stdout.write(_dumps({"agenda": agenda, "ruleclock": ruleclock}))
        return EXIT_OK
    lines = ["Sunlight digest"]
    if agenda is not None:
        lines.append(
            f"Agenda {agenda['body_id']} ({agenda['before_date']} -> {agenda['after_date']}): "
            f"{agenda['added']} added, {agenda['removed']} removed, "
            f"{agenda['changed']} changed, {agenda['unchanged']} unchanged"
        )
    if ruleclock is not None:
        lines.append(
            f"Rule clock as of {ruleclock['as_of']} (minimum {ruleclock['min_days']} days): "
            f"{ruleclock['rules']} rules, {ruleclock['open']} open, "
            f"{ruleclock['closed']} closed, {ruleclock['upcoming']} upcoming, "
            f"{ruleclock['below_minimum']} below minimum"
        )
    sys.stdout.write("\n".join(lines) + "\n")
    return EXIT_OK


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=_PROG, description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)

    pilots = commands.add_parser("list-pilots", help="list public-record pilot programs")
    pilots.add_argument("--registry", metavar="FILE",
                        help="JSON object with a pilots list (default: built-in registry)")
    pilots.add_argument("--kind", help="only list pilots of this jurisdiction kind")
    pilots.set_defaults(handler=_list_pilots)

    agenda = commands.add_parser("diff-agenda", help="diff two agenda snapshots")
    agenda.add_argument("before", help="JSON agenda snapshot of the earlier fetch")
    agenda.add_argument("after", help="JSON agenda snapshot of the later fetch")
    agenda.set_defaults(handler=_diff_agenda)

    ruleclock = commands.add_parser("check-ruleclock",
                                    help="measure public comment periods of proposed rules")
    ruleclock.add_argument("rules", help="JSON object with a rules list")
    ruleclock.add_argument("--as-of", required=True, metavar="DATE",
                           help="reference date (YYYY-MM-DD)")
    ruleclock.add_argument("--min-days", type=int, default=_DEFAULT_MIN_DAYS,
                           help=f"minimum comment period in days (default {_DEFAULT_MIN_DAYS})")
    ruleclock.set_defaults(handler=_check_ruleclock)

    digest = commands.add_parser("render-digest", help="summarise agenda and rule-clock results")
    digest.add_argument("--agenda", metavar="FILE", help="output of diff-agenda --json")
    digest.add_argument("--ruleclock", metavar="FILE", help="output of check-ruleclock --json")
    digest.set_defaults(handler=_render_digest)

    for command in (pilots, agenda, ruleclock, digest):
        command.add_argument("--json", action="store_true", help="print sorted JSON")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Run the CLI and return a process exit code (0, 1 or 2)."""
    try:
        args = _parser().parse_args(argv)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else EXIT_ERROR
    try:
        return args.handler(args)
    except (OSError, ValueError) as exc:
        print(f"{_PROG}: error: {exc}", file=sys.stderr)
        return EXIT_ERROR


if __name__ == "__main__":
    raise SystemExit(main())
