"""Deterministic GitHub Pages hosting artifacts for a public Sunlight portal.

Given the files of a static site (for example the output of
:func:`~subnet_contracts.sunlight.portal_site.build_static_sunlight_portal`)
and the URL it is published at, this module generates:

``.nojekyll``
    Empty marker telling GitHub Pages to serve the files without Jekyll.
``robots.txt``
    Allows all crawlers and points at the sitemap.  Crawlers only read this
    file from the root of a host, so it has no effect on a project site
    published under a path such as ``https://org.github.io/portal/``.
``sitemap.xml``
    One entry per HTML page (``404.html`` excluded); ``index.html`` is listed
    as its directory URL.
``manifest.sha256``
    ``sha256sum -c`` compatible digests of every site file and of the three
    artifacts above (not of itself).

:func:`build_github_pages_deploy_plan` is pure.
:func:`write_github_pages_deploy_plan` reads a site directory and writes the
artifacts into it; nothing is uploaded and no network is used.  The four
artifact files at the site root are owned by this module: existing ones are
replaced.  Output depends only on the file paths, their bytes and the base
URL, so identical sites yield byte-identical artifacts.
"""
from __future__ import annotations

import hashlib
import os
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit
from xml.sax.saxutils import escape

__all__ = [
    "ARTIFACT_FILES",
    "build_github_pages_deploy_plan",
    "write_github_pages_deploy_plan",
]

ARTIFACT_FILES = (".nojekyll", "robots.txt", "sitemap.xml", "manifest.sha256")

_SITEMAP_URL_LIMIT = 50_000
_URL_CHARS = re.compile(r"[!-~]+")
_UNSAFE_PATH = re.compile(r"[\x00-\x1f\x7f\\\ud800-\udfff]")


def _base_url(value: Any) -> str:
    if not isinstance(value, str):
        raise TypeError("base_url: must be a string")
    if not _URL_CHARS.fullmatch(value) or "?" in value or "#" in value:
        raise ValueError("base_url: must be a printable ASCII URL without query or fragment")
    parts = urlsplit(value)
    if parts.scheme not in ("http", "https") or not parts.hostname or "@" in parts.netloc:
        raise ValueError("base_url: must be an absolute http(s) URL without credentials")
    return value if value.endswith("/") else value + "/"


def _path(value: Any) -> str:
    if not isinstance(value, str):
        raise TypeError("files: paths must be strings")
    if _UNSAFE_PATH.search(value) or any(part in ("", ".", "..") for part in value.split("/")):
        raise ValueError(f"files: unsafe or non-relative path {value!r}")
    return value


def _page_url(base_url: str, path: str) -> str:
    head, _, name = path.rpartition("/")
    if name == "index.html":
        path = f"{head}/" if head else ""
    return base_url + quote(path, safe="/")


def _render_sitemap(base_url: str, paths: list[str]) -> str:
    urls = sorted(
        _page_url(base_url, path)
        for path in paths
        if path.lower().endswith((".html", ".htm")) and path != "404.html"
    )
    if len(urls) > _SITEMAP_URL_LIMIT:
        raise ValueError(f"files: a sitemap holds at most {_SITEMAP_URL_LIMIT} pages")
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">',
        *(f"  <url><loc>{escape(url)}</loc></url>" for url in urls),
        "</urlset>",
    ]
    return "\n".join(lines) + "\n"


def build_github_pages_deploy_plan(
    files: Mapping[str, bytes | str], *, base_url: str
) -> dict[str, Any]:
    """Plan a GitHub Pages deploy of ``files`` published at ``base_url``.

    ``files`` maps site-relative POSIX paths to their content (``str`` is
    encoded as UTF-8).  Entries named in :data:`ARTIFACT_FILES` are ignored
    and regenerated.  Returns a mapping with:

    - ``base_url``: the normalised URL, ending in ``/``;
    - ``artifacts``: text of each file in :data:`ARTIFACT_FILES`;
    - ``files``: sorted paths of everything to publish.

    Raises :class:`TypeError` or :class:`ValueError` for invalid input.
    """
    base = _base_url(base_url)
    if not isinstance(files, Mapping):
        raise TypeError("files: must be a mapping")
    site: dict[str, bytes] = {}
    for name, content in files.items():
        path = _path(name)
        if path in ARTIFACT_FILES:
            continue
        if isinstance(content, str):
            content = content.encode("utf-8")
        if not isinstance(content, bytes):
            raise TypeError(f"files[{path!r}]: must be bytes or str")
        site[path] = content

    artifacts = {
        ".nojekyll": "",
        "robots.txt": f"User-agent: *\nAllow: /\n\nSitemap: {base}sitemap.xml\n",
        "sitemap.xml": _render_sitemap(base, list(site)),
    }
    site.update((name, text.encode("utf-8")) for name, text in artifacts.items())
    artifacts["manifest.sha256"] = "".join(
        f"{hashlib.sha256(site[path]).hexdigest()}  {path}\n" for path in sorted(site)
    )
    return {
        "base_url": base,
        "artifacts": artifacts,
        "files": sorted([*site, "manifest.sha256"]),
    }


def _raise(error: OSError) -> None:
    raise error


def _read_site(root: Path) -> dict[str, bytes]:
    files = {}
    for directory, dirnames, filenames in os.walk(root, onerror=_raise):
        dirnames[:] = [name for name in dirnames if name != ".git"]
        for name in [*dirnames, *filenames]:
            entry = Path(directory, name)
            path = entry.relative_to(root).as_posix()
            # A link could publish content from outside the site.
            if entry.is_symlink():
                raise ValueError(f"site_dir: symbolic links are not allowed: {path!r}")
            if name == ".git" or entry.is_dir():
                continue
            if not entry.is_file():
                raise ValueError(f"site_dir: not a regular file: {path!r}")
            files[path] = entry.read_bytes()
    return files


def write_github_pages_deploy_plan(site_dir: str | Path, *, base_url: str) -> dict[str, Any]:
    """Write the hosting artifacts for the static site in ``site_dir``.

    ``.git`` entries are skipped; symbolic links and special files are
    rejected.  Returns the plan of :func:`build_github_pages_deploy_plan`.
    Raises before writing anything if the site or ``base_url`` is invalid.
    """
    root = Path(site_dir)
    if not root.is_dir():
        raise ValueError("site_dir: must be an existing directory")
    plan = build_github_pages_deploy_plan(_read_site(root), base_url=base_url)
    for name in ARTIFACT_FILES:
        (root / name).write_bytes(plan["artifacts"][name].encode("utf-8"))
    return plan
