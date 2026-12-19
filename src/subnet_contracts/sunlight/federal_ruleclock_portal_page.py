"""Standalone HTML page listing open federal proposed rules by comment deadline.

:func:`render_federal_ruleclock_page` takes rule records normalised by
:func:`subnet_contracts.sunlight.federal_ruleclock.normalize_federal_rule`
and a reference instant, and returns one self-contained HTML document with a
single table. Only proposed rules (``document_type`` of ``"Proposed Rule"``)
whose comment period is still open at the reference instant are listed,
soonest deadline first. Rules without a recorded deadline are omitted.

Each row links to the rule on regulations.gov: the document page for
Regulations.gov records, the docket page for Federal Register records that
name a docket, and a regulations.gov search for the document number
otherwise. The page reports deadlines and nothing else: there are no
summaries, scripts, or remote assets, every value is HTML-escaped, and
identical inputs yield byte-identical output.
"""
from __future__ import annotations

import html
from collections.abc import Iterable, Mapping
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote, urlencode

from subnet_contracts.sunlight.federal_ruleclock import compute_comment_countdown

__all__ = ["DEFAULT_TITLE", "REGULATIONS_GOV", "render_federal_ruleclock_page"]

DEFAULT_TITLE = "Federal RuleClock"
REGULATIONS_GOV = "https://www.regulations.gov"
_PROPOSED_RULE = "proposed rule"

_CSP = "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'"

_STYLE = """
body{margin:0 auto;max-width:72rem;padding:1rem;font:16px/1.5 system-ui,sans-serif;color:#1a1a1a;background:#fff}
h1{font-size:1.5rem;margin:0 0 .5rem}
a{color:#1f4e79}
table{border-collapse:collapse;width:100%;font-size:.95rem}
th,td{border:1px solid #ccc;padding:.35rem .5rem;text-align:left;vertical-align:top}
td.num{text-align:right;font-variant-numeric:tabular-nums}
"""


def _escape(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _reference_text(value: datetime | str) -> str:
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            raise ValueError("reference_utc: must be an ISO 8601 timestamp") from None
    if not isinstance(value, datetime):
        raise ValueError("reference_utc: must be a datetime or ISO 8601 string")
    if value.utcoffset() is None:
        raise ValueError("reference_utc: must include a UTC offset")
    moment = value.astimezone(timezone.utc).replace(microsecond=0)
    return moment.isoformat().replace("+00:00", "Z")


def _regulations_gov_url(rule: Mapping[str, Any]) -> str:
    document_id = str(rule["document_id"])
    if rule.get("source") == "regulations_gov":
        return f"{REGULATIONS_GOV}/document/{quote(document_id, safe='')}"
    dockets = rule.get("docket_ids") or []
    if dockets:
        return f"{REGULATIONS_GOV}/docket/{quote(str(dockets[0]), safe='')}"
    return f"{REGULATIONS_GOV}/search?{urlencode({'filter': document_id})}"


def _is_proposed_rule(rule: Mapping[str, Any]) -> bool:
    document_type = rule.get("document_type")
    return isinstance(document_type, str) and document_type.strip().lower() == _PROPOSED_RULE


def _open_rows(rules: Iterable[Mapping[str, Any]], reference_utc: str) -> list[dict[str, Any]]:
    rows = []
    seen: set[tuple[Any, Any]] = set()
    for index, rule in enumerate(rules):
        if not isinstance(rule, Mapping):
            raise ValueError(f"rules[{index}]: must be an object")
        key = (rule.get("source"), rule.get("document_id"))
        if key in seen:
            raise ValueError(f"rules[{index}]: duplicate rule {key[0]}:{key[1]}")
        seen.add(key)
        if not _is_proposed_rule(rule) or rule.get("comment_close_utc") is None:
            continue
        countdown = compute_comment_countdown(rule, reference_utc)
        if countdown["status"] == "closed":
            continue
        rows.append({"rule": rule, "countdown": countdown})
    rows.sort(
        key=lambda row: (
            row["countdown"]["seconds_remaining"],
            str(row["rule"].get("source")),
            str(row["rule"]["document_id"]),
        )
    )
    return rows


def _render_row(row: Mapping[str, Any]) -> str:
    rule, countdown = row["rule"], row["countdown"]
    agencies = "; ".join(str(agency) for agency in rule.get("agencies") or [])
    dockets = "; ".join(str(docket) for docket in rule.get("docket_ids") or [])
    url = _regulations_gov_url(rule)
    return (
        "<tr>"
        f'<td class="num">{countdown["countdown"]["days"]}</td>'
        f'<td><time datetime="{_escape(countdown["comment_close_utc"])}">'
        f'{_escape(countdown["comment_close_utc"])}</time></td>'
        f"<td>{_escape(rule['title'])}</td>"
        f"<td>{_escape(agencies)}</td>"
        f"<td>{_escape(dockets)}</td>"
        f'<td><a href="{_escape(url)}" rel="noopener">{_escape(url)}</a></td>'
        "</tr>"
    )


def render_federal_ruleclock_page(
    rules: Iterable[Mapping[str, Any]],
    reference_utc: datetime | str,
    *,
    title: str = DEFAULT_TITLE,
) -> str:
    """Render open proposed rules as a standalone HTML table, soonest deadline first.

    ``reference_utc`` is the instant the countdowns are measured from; the
    "Days left" column is the number of whole days remaining. Raises
    ``ValueError`` for malformed records, duplicate ``(source, document_id)``
    pairs, an empty ``title``, or a reference without a UTC offset.
    """
    if not isinstance(title, str) or not title.strip():
        raise ValueError("title: must be a non-empty string")
    if isinstance(rules, (str, bytes, Mapping)):
        raise ValueError("rules: must be an iterable of rule records")
    reference = _reference_text(reference_utc)
    rows = _open_rows(rules, reference)
    if rows:
        body = "\n".join(_render_row(row) for row in rows)
    else:
        body = '<tr><td colspan="6">No open proposed rules.</td></tr>'
    heading = _escape(" ".join(title.split()))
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
        f"<h1>{heading}</h1>\n"
        f'<p>As of <time datetime="{reference}">{reference}</time></p>\n'
        "<table>\n"
        "<thead><tr>"
        '<th scope="col">Days left</th>'
        '<th scope="col">Comments close (UTC)</th>'
        '<th scope="col">Title</th>'
        '<th scope="col">Agency</th>'
        '<th scope="col">Docket</th>'
        '<th scope="col">Regulations.gov</th>'
        "</tr></thead>\n"
        f"<tbody>\n{body}\n</tbody>\n"
        "</table>\n"
        "</body>\n"
        "</html>\n"
    )
