"""Unified static HTML portal for the locked Federal pilot districts.

:func:`build_federal_pilots_portal` renders one self-contained HTML document
with a section for each of the five locked districts (NY-18, NY-01, NY-12,
SC-01, WY-AL) plus the Federal RuleClock and ContractTrail feeds, in the
canonical roster order. Sections come from
:mod:`subnet_contracts.sunlight.pilot_roster`; callers supply records per
``jurisdiction_id``. Each record is a mapping with a required ``title`` and
optional ``url`` (http/https only), ``date`` and ``detail``. Values are
HTML-escaped, there are no scripts or remote assets, and identical inputs
yield byte-identical output.
"""
from __future__ import annotations

import html
from collections.abc import Iterable, Mapping
from typing import Any
from urllib.parse import urlparse

from subnet_contracts.sunlight.pilot_roster import list_by_tier

__all__ = ["DEFAULT_TITLE", "FEDERAL_PORTAL_IDS", "build_federal_pilots_portal"]

DEFAULT_TITLE = "Federal Pilots Portal"
FEDERAL_PORTAL_IDS: tuple[str, ...] = tuple(j.jurisdiction_id for j in list_by_tier("federal"))

_CSP = "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'"
_STYLE = """
body{margin:0 auto;max-width:60rem;padding:1rem;font:16px/1.5 system-ui,sans-serif;color:#1a1a1a;background:#fff}
h1{font-size:1.5rem}
h2{font-size:1.2rem;margin-top:1.5rem}
a{color:#1f4e79}
"""


def _escape(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _safe_url(value: Any, where: str) -> str:
    if not isinstance(value, str) or urlparse(value).scheme not in ("http", "https"):
        raise ValueError(f"{where}: url must be an http(s) URL")
    return value


def _render_item(item: Any, where: str) -> str:
    if not isinstance(item, Mapping):
        raise ValueError(f"{where}: must be an object")
    title = item.get("title")
    if not isinstance(title, str) or not title.strip():
        raise ValueError(f"{where}: title must be a non-empty string")
    text = _escape(title)
    if item.get("url") is not None:
        url = _safe_url(item["url"], where)
        text = f'<a href="{_escape(url)}" rel="noopener">{text}</a>'
    for key in ("date", "detail"):
        if item.get(key) is not None:
            text += f" &mdash; {_escape(item[key])}"
    return f"<li>{text}</li>"


def build_federal_pilots_portal(
    records: Mapping[str, Iterable[Mapping[str, Any]]] | None = None,
    *,
    title: str = DEFAULT_TITLE,
) -> str:
    """Render the portal; ``records`` maps ``jurisdiction_id`` to record lists.

    Raises ``ValueError`` for an empty title, malformed records, or ids that
    are not one of :data:`FEDERAL_PORTAL_IDS`.
    """
    if not isinstance(title, str) or not title.strip():
        raise ValueError("title: must be a non-empty string")
    if records is None:
        records = {}
    if not isinstance(records, Mapping):
        raise ValueError("records: must be a mapping of jurisdiction_id to records")
    unknown = sorted(str(k) for k in records if k not in FEDERAL_PORTAL_IDS)
    if unknown:
        raise ValueError(f"records: unknown federal pilot id(s): {', '.join(unknown)}")
    heading = _escape(" ".join(title.split()))
    sections = []
    nav = []
    for entry in list_by_tier("federal"):
        jid = entry.jurisdiction_id
        items = records.get(jid) or []
        if isinstance(items, (str, bytes, Mapping)):
            raise ValueError(f"records[{jid}]: must be a list of records")
        lines = [_render_item(item, f"records[{jid}][{i}]") for i, item in enumerate(items)]
        body = "\n".join(lines) if lines else "<li>No records yet.</li>"
        nav.append(f'<li><a href="#{_escape(jid)}">{_escape(entry.name)}</a></li>')
        sections.append(
            f'<section id="{_escape(jid)}">\n<h2>{_escape(entry.name)}</h2>\n<ul>\n{body}\n</ul>\n</section>'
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
        f"<h1>{heading}</h1>\n"
        f'<nav aria-label="Sections"><ul>\n{chr(10).join(nav)}\n</ul></nav>\n'
        f"{chr(10).join(sections)}\n"
        "</body>\n"
        "</html>\n"
    )
