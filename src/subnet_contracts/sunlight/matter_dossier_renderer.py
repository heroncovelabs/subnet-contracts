"""Permanent standalone HTML + JSON dossier page for one civic matter.

:func:`build_matter_dossier` validates a matter record drawn from public
records and returns a normalised dossier: what is proposed, the responsible
body, the official status, the next known action, a chronological history,
amendments, recorded votes, source documents, and the final disposition.
:func:`render_matter_dossier_json` and :func:`render_matter_dossier_html`
serialise that dossier; :func:`render_matter_dossier` returns both.

Only the whitelisted public-record fields documented below are carried into
the dossier; anything else on the input (notes, contact details, internal
flags) is dropped. Roll calls record official votes cast by members of a
public body and nothing about them beyond that. Links must be ``http`` or
``https`` URLs, the HTML page has no scripts or remote assets, every value is
HTML-escaped, and identical inputs yield byte-identical output.
"""
from __future__ import annotations

import html
import json
import re
from collections.abc import Mapping, Sequence
from datetime import date
from typing import Any
from urllib.parse import urlsplit

__all__ = [
    "SCHEMA_VERSION",
    "VOTE_CHOICES",
    "build_matter_dossier",
    "dossier_slug",
    "render_matter_dossier",
    "render_matter_dossier_html",
    "render_matter_dossier_json",
]

SCHEMA_VERSION = "sunlight.matter_dossier.v1"
VOTE_CHOICES = ("yes", "no", "abstain", "absent")

_SLUG_INVALID = re.compile(r"[^a-z0-9]+")

_CSP = "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'"

_STYLE = """
body{margin:0 auto;max-width:60rem;padding:1rem;font:16px/1.5 system-ui,sans-serif;color:#1a1a1a;background:#fff}
h1{font-size:1.5rem;margin:0 0 .5rem}
h2{font-size:1.2rem;margin:1.5rem 0 .5rem}
a{color:#1f4e79}
dt{font-weight:600}
table{border-collapse:collapse;width:100%;font-size:.95rem}
th,td{border:1px solid #ccc;padding:.35rem .5rem;text-align:left;vertical-align:top}
td.num{text-align:right;font-variant-numeric:tabular-nums}
"""


def _escape(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _text(value: Any, path: str, *, required: bool = True) -> str | None:
    if isinstance(value, str) and value.strip():
        return " ".join(value.split())
    if value is None and not required:
        return None
    raise ValueError(f"{path}: must be a non-empty string")


def _date(value: Any, path: str, *, required: bool = True) -> str | None:
    if value is None and not required:
        return None
    if isinstance(value, date):
        return value.isoformat()[:10]
    if isinstance(value, str):
        try:
            return date.fromisoformat(value.strip()).isoformat()
        except ValueError:
            pass
    raise ValueError(f"{path}: must be an ISO 8601 date (YYYY-MM-DD)")


def _url(value: Any, path: str) -> str:
    text = _text(value, path)
    parts = urlsplit(text)
    if parts.scheme.lower() not in ("http", "https") or not parts.netloc:
        raise ValueError(f"{path}: must be an http(s) URL")
    return text


def _mapping(value: Any, path: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{path}: must be an object")
    return value


def _records(value: Any, path: str) -> list[Mapping[str, Any]]:
    if value is None:
        return []
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise ValueError(f"{path}: must be a list")
    return [_mapping(item, f"{path}[{index}]") for index, item in enumerate(value)]


def _chronological(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    # Stable sort: same-day entries keep the order the public record lists them in.
    return sorted(items, key=lambda item: item["date"] or "9999-12-31")


def _history(value: Any) -> list[dict[str, Any]]:
    events = []
    for index, raw in enumerate(_records(value, "history")):
        path = f"history[{index}]"
        events.append(
            {
                "date": _date(raw.get("date"), f"{path}.date"),
                "action": _text(raw.get("action"), f"{path}.action"),
                "body": _text(raw.get("body"), f"{path}.body", required=False),
            }
        )
    return _chronological(events)


def _amendments(value: Any) -> list[dict[str, Any]]:
    amendments = []
    seen: set[str] = set()
    for index, raw in enumerate(_records(value, "amendments")):
        path = f"amendments[{index}]"
        amendment_id = _text(raw.get("amendment_id"), f"{path}.amendment_id")
        if amendment_id in seen:
            raise ValueError(f"{path}: duplicate amendment {amendment_id}")
        seen.add(amendment_id)
        amendments.append(
            {
                "amendment_id": amendment_id,
                "date": _date(raw.get("date"), f"{path}.date"),
                "description": _text(raw.get("description"), f"{path}.description"),
                "sponsor": _text(raw.get("sponsor"), f"{path}.sponsor", required=False),
                "status": _text(raw.get("status"), f"{path}.status", required=False),
            }
        )
    return _chronological(amendments)


def _vote_choice(value: Any, path: str) -> str:
    choice = value.strip().lower() if isinstance(value, str) else None
    if choice not in VOTE_CHOICES:
        raise ValueError(f"{path}: must be one of {', '.join(VOTE_CHOICES)}")
    return choice


def _tally(raw: Mapping[str, Any], path: str, roll_call: list[dict[str, str]]) -> dict[str, int]:
    counted = {choice: 0 for choice in VOTE_CHOICES}
    for entry in roll_call:
        counted[entry["vote"]] += 1
    given = raw.get("tally")
    if given is None:
        if not roll_call:
            raise ValueError(f"{path}: needs a tally or a roll_call")
        return counted
    given = _mapping(given, f"{path}.tally")
    unknown = sorted(set(given) - set(VOTE_CHOICES))
    if unknown:
        raise ValueError(f"{path}.tally: unknown choice {unknown[0]}")
    tally = {}
    for choice in VOTE_CHOICES:
        count = given.get(choice, 0)
        if isinstance(count, bool) or not isinstance(count, int) or count < 0:
            raise ValueError(f"{path}.tally.{choice}: must be a non-negative integer")
        tally[choice] = count
    if roll_call and tally != counted:
        raise ValueError(f"{path}: tally does not match roll_call")
    return tally


def _votes(value: Any) -> list[dict[str, Any]]:
    votes = []
    for index, raw in enumerate(_records(value, "votes")):
        path = f"votes[{index}]"
        roll_call = []
        members: set[str] = set()
        for position, entry in enumerate(_records(raw.get("roll_call"), f"{path}.roll_call")):
            entry_path = f"{path}.roll_call[{position}]"
            member = _text(entry.get("member"), f"{entry_path}.member")
            if member in members:
                raise ValueError(f"{entry_path}: duplicate member {member}")
            members.add(member)
            roll_call.append({"member": member, "vote": _vote_choice(entry.get("vote"), f"{entry_path}.vote")})
        votes.append(
            {
                "date": _date(raw.get("date"), f"{path}.date"),
                "body": _text(raw.get("body"), f"{path}.body"),
                "motion": _text(raw.get("motion"), f"{path}.motion"),
                "result": _text(raw.get("result"), f"{path}.result"),
                "tally": _tally(raw, path, roll_call),
                "roll_call": sorted(roll_call, key=lambda entry: entry["member"]),
            }
        )
    return _chronological(votes)


def _documents(value: Any) -> list[dict[str, Any]]:
    documents = []
    seen: set[str] = set()
    for index, raw in enumerate(_records(value, "documents")):
        path = f"documents[{index}]"
        url = _url(raw.get("url"), f"{path}.url")
        if url in seen:
            raise ValueError(f"{path}: duplicate document {url}")
        seen.add(url)
        documents.append(
            {
                "title": _text(raw.get("title"), f"{path}.title"),
                "url": url,
                "date": _date(raw.get("date"), f"{path}.date", required=False),
                "kind": _text(raw.get("kind"), f"{path}.kind", required=False),
            }
        )
    return _chronological(documents)


def _next_action(value: Any) -> dict[str, Any] | None:
    if value is None:
        return None
    raw = _mapping(value, "next_action")
    return {
        "date": _date(raw.get("date"), "next_action.date", required=False),
        "action": _text(raw.get("action"), "next_action.action"),
        "body": _text(raw.get("body"), "next_action.body", required=False),
    }


def _disposition(value: Any) -> dict[str, Any] | None:
    if value is None:
        return None
    raw = _mapping(value, "disposition")
    return {
        "date": _date(raw.get("date"), "disposition.date"),
        "outcome": _text(raw.get("outcome"), "disposition.outcome"),
        "summary": _text(raw.get("summary"), "disposition.summary", required=False),
    }


def dossier_slug(matter_id: str) -> str:
    """Return the permanent, URL-safe file stem for a matter's dossier page."""
    slug = _SLUG_INVALID.sub("-", _text(matter_id, "matter_id").lower()).strip("-")
    if not slug:
        raise ValueError("matter_id: must contain a letter or digit")
    return slug


def build_matter_dossier(matter: Mapping[str, Any]) -> dict[str, Any]:
    """Validate a public-record matter and return its normalised dossier.

    Required: ``matter_id``, ``title``, ``proposal``, ``responsible_body`` and
    ``status``. Optional: ``jurisdiction``, ``next_action``, ``history``,
    ``amendments``, ``votes``, ``documents`` and ``disposition``. History,
    amendments, votes and documents are ordered by date, keeping the input
    order for same-day entries. Raises ``ValueError`` naming the offending
    field for malformed input; unknown fields are dropped.
    """
    matter = _mapping(matter, "matter")
    matter_id = _text(matter.get("matter_id"), "matter_id")
    disposition = _disposition(matter.get("disposition"))
    return {
        "schema": SCHEMA_VERSION,
        "matter_id": matter_id,
        "slug": dossier_slug(matter_id),
        "title": _text(matter.get("title"), "title"),
        "jurisdiction": _text(matter.get("jurisdiction"), "jurisdiction", required=False),
        "proposal": _text(matter.get("proposal"), "proposal"),
        "responsible_body": _text(matter.get("responsible_body"), "responsible_body"),
        "status": _text(matter.get("status"), "status"),
        "is_final": disposition is not None,
        "next_action": _next_action(matter.get("next_action")),
        "history": _history(matter.get("history")),
        "amendments": _amendments(matter.get("amendments")),
        "votes": _votes(matter.get("votes")),
        "documents": _documents(matter.get("documents")),
        "disposition": disposition,
    }


def render_matter_dossier_json(dossier: Mapping[str, Any]) -> str:
    """Serialise a dossier as canonical JSON (sorted keys, trailing newline)."""
    return json.dumps(dossier, sort_keys=True, indent=2, ensure_ascii=False) + "\n"


def _time(value: str | None) -> str:
    if value is None:
        return "Date not recorded"
    return f'<time datetime="{_escape(value)}">{_escape(value)}</time>'


def _optional(value: str | None) -> str:
    return "" if value is None else _escape(value)


def _table(headers: Sequence[str], rows: list[str], empty: str) -> str:
    if not rows:
        return f"<p>{_escape(empty)}</p>\n"
    head = "".join(f'<th scope="col">{_escape(header)}</th>' for header in headers)
    body = "\n".join(rows)
    return f"<table>\n<thead><tr>{head}</tr></thead>\n<tbody>\n{body}\n</tbody>\n</table>\n"


def _history_section(dossier: Mapping[str, Any]) -> str:
    rows = [
        f"<tr><td>{_time(event['date'])}</td><td>{_escape(event['action'])}</td>"
        f"<td>{_optional(event['body'])}</td></tr>"
        for event in dossier["history"]
    ]
    return _table(("Date", "Action", "Body"), rows, "No history recorded.")


def _amendments_section(dossier: Mapping[str, Any]) -> str:
    rows = [
        f"<tr><td>{_escape(item['amendment_id'])}</td><td>{_time(item['date'])}</td>"
        f"<td>{_escape(item['description'])}</td><td>{_optional(item['sponsor'])}</td>"
        f"<td>{_optional(item['status'])}</td></tr>"
        for item in dossier["amendments"]
    ]
    return _table(("Amendment", "Date", "Description", "Sponsor", "Status"), rows, "No amendments recorded.")


def _vote_block(vote: Mapping[str, Any]) -> str:
    tally = vote["tally"]
    counts = ", ".join(f"{choice.capitalize()} {tally[choice]}" for choice in VOTE_CHOICES)
    block = (
        "<article>\n"
        f"<h3>{_time(vote['date'])} &middot; {_escape(vote['body'])}</h3>\n"
        f"<p>Motion: {_escape(vote['motion'])}</p>\n"
        f"<p>Result: <strong>{_escape(vote['result'])}</strong> ({counts})</p>\n"
    )
    if vote["roll_call"]:
        rows = [
            f"<tr><td>{_escape(entry['member'])}</td><td>{_escape(entry['vote'].capitalize())}</td></tr>"
            for entry in vote["roll_call"]
        ]
        block += _table(("Member", "Vote"), rows, "")
    return block + "</article>\n"


def _votes_section(dossier: Mapping[str, Any]) -> str:
    if not dossier["votes"]:
        return "<p>No recorded votes.</p>\n"
    return "".join(_vote_block(vote) for vote in dossier["votes"])


def _documents_section(dossier: Mapping[str, Any]) -> str:
    items = []
    for document in dossier["documents"]:
        details = [value for value in (document["kind"], document["date"]) if value is not None]
        suffix = f" ({_escape(', '.join(details))})" if details else ""
        items.append(
            f'<li><a href="{_escape(document["url"])}" rel="noopener">{_escape(document["title"])}</a>{suffix}</li>'
        )
    if not items:
        return "<p>No source documents recorded.</p>\n"
    return "<ul>\n" + "\n".join(items) + "\n</ul>\n"


def _next_action_text(dossier: Mapping[str, Any]) -> str:
    action = dossier["next_action"]
    if action is None:
        return "None scheduled"
    text = _escape(action["action"])
    if action["body"] is not None:
        text += f" &middot; {_escape(action['body'])}"
    if action["date"] is not None:
        text += f" &middot; {_time(action['date'])}"
    return text


def _disposition_section(dossier: Mapping[str, Any]) -> str:
    disposition = dossier["disposition"]
    if disposition is None:
        return "<p>No final disposition recorded; this matter is pending.</p>\n"
    text = f"<p><strong>{_escape(disposition['outcome'])}</strong> on {_time(disposition['date'])}</p>\n"
    if disposition["summary"] is not None:
        text += f"<p>{_escape(disposition['summary'])}</p>\n"
    return text


def render_matter_dossier_html(dossier: Mapping[str, Any]) -> str:
    """Render a dossier from :func:`build_matter_dossier` as a standalone HTML page."""
    heading = _escape(f"{dossier['matter_id']}: {dossier['title']}")
    jurisdiction = dossier["jurisdiction"]
    summary = (
        "<dl>\n"
        + (f"<dt>Jurisdiction</dt><dd>{_escape(jurisdiction)}</dd>\n" if jurisdiction else "")
        + f"<dt>Responsible body</dt><dd>{_escape(dossier['responsible_body'])}</dd>\n"
        f"<dt>Official status</dt><dd>{_escape(dossier['status'])}</dd>\n"
        f"<dt>Next known action</dt><dd>{_next_action_text(dossier)}</dd>\n"
        "</dl>\n"
    )
    return (
        "<!DOCTYPE html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f'<meta http-equiv="Content-Security-Policy" content="{_CSP}">\n'
        f"<title>{heading}</title>\n"
        f"<style>{_STYLE}</style>\n"
        "</head>\n"
        "<body>\n"
        f'<main id="{_escape(dossier["slug"])}">\n'
        f"<h1>{heading}</h1>\n"
        f"{summary}"
        '<section id="proposal">\n<h2>What is proposed</h2>\n'
        f"<p>{_escape(dossier['proposal'])}</p>\n</section>\n"
        f'<section id="history">\n<h2>History</h2>\n{_history_section(dossier)}</section>\n'
        f'<section id="amendments">\n<h2>Amendments</h2>\n{_amendments_section(dossier)}</section>\n'
        f'<section id="votes">\n<h2>Recorded votes</h2>\n{_votes_section(dossier)}</section>\n'
        f'<section id="documents">\n<h2>Source documents</h2>\n{_documents_section(dossier)}</section>\n'
        f'<section id="disposition">\n<h2>Final disposition</h2>\n{_disposition_section(dossier)}</section>\n'
        "<footer><p>Compiled solely from public records.</p></footer>\n"
        "</main>\n"
        "</body>\n"
        "</html>\n"
    )


def render_matter_dossier(matter: Mapping[str, Any]) -> dict[str, str]:
    """Build a matter's dossier and return its ``slug``, ``html`` and ``json`` renderings."""
    dossier = build_matter_dossier(matter)
    return {
        "slug": dossier["slug"],
        "html": render_matter_dossier_html(dossier),
        "json": render_matter_dossier_json(dossier),
    }
