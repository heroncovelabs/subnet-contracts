"""Offline end-to-end demo of the Sunlight on Government pilot pipeline.

:func:`run_sunlight_demo` runs every stage on bundled fixture records for the
Town of Tuxedo pilot and returns the results as one JSON-compatible mapping:

1. **Snapshots** -- two captures of the Town Board agenda are stored in a
   content-addressed :class:`~subnet_contracts.sunlight.snapshot_store.SnapshotStore`
   and checked with :func:`verify_snapshot_integrity`.
2. **AgendaDiff** -- the captures are compared item by item with
   :func:`~subnet_contracts.sunlight.agenda_diff.diff_agendas`.
3. **RuleClock** -- a Federal Register proposed rule is normalised and its
   public comment countdown measured.
4. **ContractTrail** -- a road resurfacing bid tabulation is measured against
   the engineer's estimate.
5. **5-D Accessibility Index** -- the observed records are scored on the five
   dimensions of :mod:`subnet_contracts.accessibility_index`.
6. **Publishing** -- the agenda changes become verified civic diff events
   rendered as a browsable static HTML portal (``index.html`` linking to the
   ``digest.html`` change digest), Atom and RSS feeds, an iCalendar feed of the
   meeting and comment deadline, and a plain-text citizen briefing.

The fixtures are embedded in this module and every timestamp is fixed, so the
run makes no network calls, reads no wall clock and always yields
byte-identical artifacts.  When ``out_dir`` is given the artifacts are also
written there.  Only the Python standard library is used.
"""
from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any, Mapping

from subnet_contracts.accessibility_index import compute_accessibility_profile
from subnet_contracts.sunlight.agenda_diff import AgendaDiffResult, diff_agendas
from subnet_contracts.sunlight.bid_tabulation import analyze_bid_tabulation
from subnet_contracts.sunlight.civic_feed_builder import (
    render_civic_atom,
    render_civic_html,
    render_civic_rss,
)
from subnet_contracts.sunlight.federal_ruleclock import (
    compute_comment_countdown,
    normalize_federal_rule,
)
from subnet_contracts.sunlight.hearing_calendar_ics import render_public_hearings_ics
from subnet_contracts.sunlight.pilot_roster import get_jurisdiction
from subnet_contracts.sunlight.snapshot_store import (
    SnapshotStore,
    verify_snapshot_integrity,
)

__all__ = ["ARTIFACT_NAMES", "run_sunlight_demo"]

ARTIFACT_NAMES = (
    "index.html",
    "digest.html",
    "feed.atom",
    "feed.rss",
    "hearings.ics",
    "briefing.txt",
)

GENERATED_AT = "2026-03-04T00:00:00Z"
JURISDICTION_ID = "ny-town-tuxedo"
JURISDICTION_KIND = "municipality"
PUBLIC_BODY = "Town Board"
PORTAL_URL = "https://sunlight.example.org/ny-town-tuxedo/"
AGENDA_URL = "https://records.example.gov/tuxedo/town-board/2026-03-10/agenda.json"
RULE_URL = "https://records.example.gov/federal-register/2026-04512"
CONTRACT_URL = "https://records.example.gov/tuxedo/bids/RFP-2026-07"

_AGENDA_BEFORE = {
    "meeting_id": "town-board-2026-03-10",
    "meeting_date": "2026-03-10",
    "items": [
        {"item_id": "2026-031", "title": "Approve minutes of February 24", "status": "scheduled", "position": 1},
        {"item_id": "2026-032", "title": "Award road resurfacing contract RFP-2026-07", "status": "scheduled", "position": 2},
        {"item_id": "2026-033", "title": "Public hearing on Local Law 2 of 2026 (zoning)", "status": "scheduled", "position": 3},
        {"item_id": "2026-034", "title": "Library roof repair bid opening", "status": "scheduled", "position": 4},
    ],
}
_AGENDA_AFTER = {
    "meeting_id": "town-board-2026-03-10",
    "meeting_date": "2026-03-10",
    "items": [
        {"item_id": "2026-031", "title": "Approve minutes of February 24", "status": "scheduled", "position": 1},
        {"item_id": "2026-033", "title": "Public hearing on Local Law 2 of 2026 (zoning)", "status": "scheduled", "position": 2},
        {"item_id": "2026-032", "title": "Award road resurfacing contract RFP-2026-07", "status": "tabled", "position": 3},
        {"item_id": "2026-035", "title": "Budget transfer for highway department", "status": "scheduled", "position": 4},
    ],
}
_SNAPSHOT_CAPTURES = (
    (_AGENDA_BEFORE, "2026-02-24T15:00:00Z", ("2026-02-24T00:00:00Z", "2026-02-25T00:00:00Z")),
    (_AGENDA_AFTER, "2026-03-03T15:00:00Z", ("2026-03-03T00:00:00Z", "2026-03-04T00:00:00Z")),
)

_MEETING = {
    "jurisdiction_id": JURISDICTION_ID,
    "kind": "meeting",
    "title": "Town Board regular meeting",
    "start": "2026-03-10T23:00:00Z",
    "end": "2026-03-11T01:00:00Z",
    "location": "Town Hall, 1 Temple Drive",
    "agenda_url": AGENDA_URL,
    "event_id": "town-board-2026-03-10",
}

_FEDERAL_RULE = {
    "document_number": "2026-04512",
    "title": "Wetland Permits for Public Road Projects in New York and Wyoming",
    "type": "Proposed Rule",
    "agencies": [{"name": "Environmental Protection Agency"}],
    "publication_date": "2026-02-11",
    "comments_close_on": "2026-04-13",
    "docket_ids": ["EPA-HQ-OW-2026-0101"],
    "abstract": "Proposed general permit conditions for road resurfacing near wetlands.",
}
_PILOT_STATES = ("NY", "SC", "FL", "WY")

_BID_TABULATION = {
    "solicitation_id": "RFP-2026-07",
    "jurisdiction": "Town of Tuxedo",
    "procurement_method": "competitive_sealed_bid",
    "engineer_estimate": "1,200,000.00",
    "bids": [
        {"bidder": "Bidder A", "amount": "$1,150,000.00"},
        {"bidder": "Bidder B", "amount": "$1,240,500.00"},
        {"bidder": "Bidder C", "amount": "$1,310,000.00", "responsive": False},
    ],
    "amendments": [
        {"amendment_id": "CO-1", "type": "change_order", "amount": "135,000.00"},
    ],
}

# Observed traits of each public record the pipeline read.  The evidence URL
# and observation time of the agenda come from its latest snapshot.
_RECORD_TRAITS = (
    {"evidence_url": AGENDA_URL, "machine_readable": True, "publication_lag_days": 6,
     "change_history": "crawler_reconstructed", "structured_export": True, "complete": True},
    {"evidence_url": RULE_URL, "observed_at": "2026-02-11T12:00:00Z", "machine_readable": True,
     "publication_lag_days": 0, "change_history": "source_provided", "structured_export": True,
     "complete": True},
    {"evidence_url": CONTRACT_URL, "observed_at": "2026-02-20T12:00:00Z", "machine_readable": False,
     "publication_lag_days": 45, "change_history": "none", "structured_export": False,
     "complete": False},
)


def _capture_snapshots(store: SnapshotStore) -> list[Any]:
    records = []
    for payload, retrieved_at, window in _SNAPSHOT_CAPTURES:
        raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        records.append(
            store.add(
                raw,
                source_url=AGENDA_URL,
                jurisdiction_id=JURISDICTION_ID,
                retrieved_at=retrieved_at,
                observation_window=window,
            )
        )
    return records


def _civic_events(diff: AgendaDiffResult, after: Any) -> list[dict[str, Any]]:
    """Turn agenda changes into verified civic diff events backed by ``after``."""
    base = {
        "jurisdiction": get_jurisdiction(JURISDICTION_ID).name,
        "body": PUBLIC_BODY,
        "record_type": "agenda_item",
        "observed_at": after.retrieved_at,
        "source_url": after.source_url,
        "verification": {"status": "verified", "content_sha256": after.sha256},
    }
    events = []
    for kind, items in (("added", diff.added), ("removed", diff.removed)):
        for item in items:
            events.append({**base, "record_id": item.id, "change_kind": kind})
    for change in diff.modified:
        for field in change.changed_fields:
            events.append(
                {
                    **base,
                    "record_id": change.id,
                    "change_kind": "modified",
                    "field": field,
                    "before": change.before.get(field),
                    "after": change.after.get(field),
                }
            )
    return events


def _accessibility_index(latest: Any) -> dict[str, Any]:
    observations = []
    for traits in _RECORD_TRAITS:
        observation = {"verified": True, **traits}
        if traits["evidence_url"] == latest.source_url:
            observation["observed_at"] = latest.retrieved_at
            observation["verified"] = verify_snapshot_integrity(latest)
        observations.append(observation)
    profile = compute_accessibility_profile(JURISDICTION_ID, JURISDICTION_KIND, observations)
    return {
        "jurisdiction_id": profile.jurisdiction_id,
        "jurisdiction_kind": profile.jurisdiction_kind,
        "methodology_version": profile.methodology_version,
        "change_history_source_provided": profile.change_history_source_provided,
        "change_history_crawler_reconstructed": profile.change_history_crawler_reconstructed,
        "dimensions": [
            {
                "name": score.name,
                "numerator": score.numerator,
                "denominator": score.denominator,
                "ratio": score.ratio,
                "status": score.status,
                "evidence_urls": list(score.evidence_urls),
            }
            for score in profile.dimensions
        ],
    }


def _ratio_text(ratio: float | None) -> str:
    return "unknown" if ratio is None else f"{ratio:.2f}"


def _countdown_text(countdown: Mapping[str, Any]) -> str:
    parts = countdown["countdown"]
    return f"{parts['days']} days {parts['hours']} hours"


def _render_portal(result: Mapping[str, Any]) -> str:
    e = html.escape
    diff = result["agenda_diff"]
    rule = result["ruleclock"]
    contract = result["contract_trail"]
    jurisdiction = get_jurisdiction(JURISDICTION_ID)
    title = f"Sunlight on Government: {jurisdiction.name}"
    rows = "".join(
        f"<tr><td>{e(kind)}</td><td>{len(diff[kind])}</td></tr>"
        for kind in ("added", "removed", "modified", "reordered")
    )
    dimensions = "".join(
        f"<tr><td>{e(d['name'])}</td><td>{d['numerator']}/{d['denominator']}</td>"
        f"<td>{e(_ratio_text(d['ratio']))}</td></tr>"
        for d in result["accessibility_index"]["dimensions"]
    )
    links = "".join(
        f'<li><a href="{e(name)}">{e(name)}</a></li>' for name in ARTIFACT_NAMES[1:]
    )
    flags = ", ".join(contract["flags"]) or "none"
    return "".join(
        [
            "<!DOCTYPE html>",
            '<html lang="en"><head><meta charset="utf-8">',
            '<meta name="viewport" content="width=device-width, initial-scale=1">',
            '<meta http-equiv="Content-Security-Policy" '
            "content=\"default-src 'none'; style-src 'unsafe-inline'\">",
            f"<title>{e(title)}</title>",
            "<style>body{font-family:system-ui,sans-serif;max-width:60rem;margin:0 auto;"
            "padding:1rem;}table{border-collapse:collapse;}"
            "th,td{border:1px solid #cbd2d9;padding:.4rem;text-align:left;}</style>",
            f"</head><body><main><h1>{e(title)}</h1>",
            f"<p>Generated {e(result['generated_at'])} from public records.</p>",
            f'<h2>AgendaDiff: {e(PUBLIC_BODY)}</h2><p><a href="{e(AGENDA_URL)}">Official agenda</a></p>',
            f"<table><tr><th>Change</th><th>Items</th></tr>{rows}</table>",
            "<h2>RuleClock</h2>",
            f"<p>{e(rule['rule']['document_id'])}: {e(rule['rule']['title'])}. "
            f"Comment period {e(rule['countdown']['status'])}, closes "
            f"{e(rule['countdown']['comment_close_utc'])} "
            f"({e(_countdown_text(rule['countdown']))} remaining).</p>",
            "<h2>ContractTrail</h2>",
            f"<p>{e(contract['solicitation_id'])}: {contract['bid_count']} bids, "
            f"{contract['responsive_bid_count']} responsive; award "
            f"{e(contract['award_amount'] or 'none')}; flags: {e(flags)}.</p>",
            "<h2>5-D Accessibility Index</h2>",
            f"<table><tr><th>Dimension</th><th>Records</th><th>Ratio</th></tr>{dimensions}</table>",
            f"<h2>Downloads</h2><ul>{links}</ul>",
            "</main></body></html>",
        ]
    )


def _render_briefing(result: Mapping[str, Any]) -> str:
    diff = result["agenda_diff"]
    rule = result["ruleclock"]
    contract = result["contract_trail"]
    jurisdiction = get_jurisdiction(JURISDICTION_ID)
    lines = [
        "Sunlight on Government citizen briefing",
        f"Jurisdiction: {jurisdiction.name} ({jurisdiction.jurisdiction_id})",
        f"Generated: {result['generated_at']}",
        "",
        f"Agenda changes ({PUBLIC_BODY}, {AGENDA_URL}):",
    ]
    lines += [f"- {kind}: {len(diff[kind])}" for kind in ("added", "removed", "modified", "reordered")]
    lines += [
        "",
        "Federal comment deadline:",
        f"- {rule['rule']['document_id']}: {rule['countdown']['status']}, closes "
        f"{rule['countdown']['comment_close_utc']} "
        f"({_countdown_text(rule['countdown'])} remaining)",
        "",
        "Contract:",
        f"- {contract['solicitation_id']}: {contract['bid_count']} bids, "
        f"{contract['responsive_bid_count']} responsive, award {contract['award_amount']}, "
        f"change orders {contract['change_order_total']}",
        f"- flags: {', '.join(contract['flags']) or 'none'}",
        "",
        f"Accessibility index ({result['accessibility_index']['methodology_version']}):",
    ]
    lines += [
        f"- {d['name']}: {_ratio_text(d['ratio'])} ({d['numerator']}/{d['denominator']})"
        for d in result["accessibility_index"]["dimensions"]
    ]
    lines += ["", f"Portal: {PORTAL_URL}"]
    return "\n".join(lines) + "\n"


def run_sunlight_demo(out_dir: str | Path | None = None) -> dict[str, Any]:
    """Run the full offline Sunlight pilot pipeline on bundled fixtures.

    Returns a JSON-compatible mapping with each stage's results and the text
    of every artifact under ``"artifacts"``.  When ``out_dir`` is given the
    directory is created if needed, the artifacts are written into it, and
    their paths are listed under ``"written"``.
    """
    store = SnapshotStore()
    before, after = _capture_snapshots(store)
    diff = diff_agendas(json.loads(before.raw_bytes), json.loads(after.raw_bytes))

    rule = normalize_federal_rule(_FEDERAL_RULE, pilot_jurisdictions=_PILOT_STATES)
    countdown = compute_comment_countdown(rule, GENERATED_AT)

    events = _civic_events(diff, after)
    result: dict[str, Any] = {
        "jurisdiction_id": JURISDICTION_ID,
        "generated_at": GENERATED_AT,
        "snapshots": [
            {
                "sha256": record.sha256,
                "source_url": record.source_url,
                "retrieved_at": record.retrieved_at,
                "fetch_status": record.fetch_status,
                "verified": verify_snapshot_integrity(record),
            }
            for record in store
        ],
        "snapshot_comparison": SnapshotStore.compare(before, after),
        "agenda_diff": diff.to_dict(),
        "ruleclock": {"rule": rule, "countdown": countdown},
        "contract_trail": analyze_bid_tabulation(_BID_TABULATION),
        "accessibility_index": _accessibility_index(after),
        "civic_events": events,
    }

    feed_title = f"Sunlight on Government: {get_jurisdiction(JURISDICTION_ID).name}"
    calendar = [
        _MEETING,
        {
            "jurisdiction_id": "fed-ruleclock",
            "kind": "comment_deadline",
            "title": f"Comments close: {rule['title']}",
            "start": countdown["comment_close_utc"],
            "agenda_url": RULE_URL,
            "event_id": rule["document_id"],
        },
    ]
    artifacts = {
        "index.html": _render_portal(result),
        "digest.html": render_civic_html(events, title=f"{feed_title} agenda changes"),
        "feed.atom": render_civic_atom(
            events, feed_title=feed_title, feed_link=PORTAL_URL + "feed.atom"
        ),
        "feed.rss": render_civic_rss(
            events,
            channel_title=feed_title,
            channel_link=PORTAL_URL,
            description="Verified changes to public records",
        ),
        "hearings.ics": render_public_hearings_ics(
            calendar, generated_at=GENERATED_AT, calendar_name=feed_title
        ),
        "briefing.txt": _render_briefing(result),
    }
    result["artifacts"] = artifacts

    written = []
    if out_dir is not None:
        target = Path(out_dir)
        target.mkdir(parents=True, exist_ok=True)
        for name in ARTIFACT_NAMES:
            path = target / name
            path.write_bytes(artifacts[name].encode("utf-8"))
            written.append(str(path))
    result["out_dir"] = None if out_dir is None else str(out_dir)
    result["written"] = written
    return result
