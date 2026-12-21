import hashlib
import xml.etree.ElementTree as ET

import pytest

from subnet_contracts.sunlight.github_pages_deploy_plan import (
    ARTIFACT_FILES,
    build_github_pages_deploy_plan,
    write_github_pages_deploy_plan,
)

BASE = "https://example.github.io/sunlight"
NS = "{http://www.sitemaps.org/schemas/sitemap/0.9}"


def _files():
    return {
        "index.html": "<p>home</p>",
        "404.html": "<p>missing</p>",
        "ny/index.html": "<p>ny</p>",
        "ny/town & county.html": "<p>town</p>",
        "feed.atom": b"<feed/>",
    }


def _locations(plan):
    root = ET.fromstring(plan["artifacts"]["sitemap.xml"].encode("utf-8"))
    return [loc.text for loc in root.iter(f"{NS}loc")]


def test_artifacts():
    plan = build_github_pages_deploy_plan(_files(), base_url=BASE)
    assert plan["base_url"] == BASE + "/"
    assert tuple(plan["artifacts"]) == ARTIFACT_FILES
    assert plan["artifacts"][".nojekyll"] == ""
    assert plan["artifacts"]["robots.txt"] == (
        f"User-agent: *\nAllow: /\n\nSitemap: {BASE}/sitemap.xml\n"
    )
    assert _locations(plan) == [f"{BASE}/", f"{BASE}/ny/", f"{BASE}/ny/town%20%26%20county.html"]
    assert plan["files"] == sorted([*_files(), *ARTIFACT_FILES])


def test_manifest_covers_every_file_except_itself():
    plan = build_github_pages_deploy_plan(_files(), base_url=BASE)
    lines = plan["artifacts"]["manifest.sha256"].splitlines()
    digests = {path: digest for digest, path in (line.split("  ", 1) for line in lines)}
    assert list(digests) == sorted(set(plan["files"]) - {"manifest.sha256"})
    assert digests["index.html"] == hashlib.sha256(b"<p>home</p>").hexdigest()
    sitemap = plan["artifacts"]["sitemap.xml"].encode("utf-8")
    assert digests["sitemap.xml"] == hashlib.sha256(sitemap).hexdigest()


def test_deterministic_and_stale_artifacts_ignored():
    expected = build_github_pages_deploy_plan(_files(), base_url=BASE)
    files = dict(reversed(list(_files().items())))
    files.update({name: "stale" for name in ARTIFACT_FILES})
    assert build_github_pages_deploy_plan(files, base_url=BASE + "/") == expected


def test_empty_site():
    plan = build_github_pages_deploy_plan({}, base_url=BASE)
    assert _locations(plan) == []
    assert plan["files"] == sorted(ARTIFACT_FILES)


@pytest.mark.parametrize(
    "base_url",
    [
        "",
        "/relative",
        "ftp://example.org/",
        "https://user:secret@example.org/",
        "https://example.org/?q=1",
        "https://example.org/#top",
        "https://example.org/\nDisallow: /",
    ],
)
def test_invalid_base_url(base_url):
    with pytest.raises(ValueError, match="base_url"):
        build_github_pages_deploy_plan({}, base_url=base_url)


@pytest.mark.parametrize("path", ["", "/abs.html", "../up.html", "a//b", "./a", "a\\b", "a\nb"])
def test_unsafe_path(path):
    with pytest.raises(ValueError, match="files"):
        build_github_pages_deploy_plan({path: ""}, base_url=BASE)


@pytest.mark.parametrize("files", [None, {1: ""}, {"index.html": 1}])
def test_invalid_types(files):
    with pytest.raises(TypeError):
        build_github_pages_deploy_plan(files, base_url=BASE)


def test_write_is_idempotent_and_skips_git(tmp_path):
    for name, content in _files().items():
        target = tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content.encode() if isinstance(content, str) else content)
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "HEAD").write_text("ref")

    first = write_github_pages_deploy_plan(tmp_path, base_url=BASE)
    assert first == build_github_pages_deploy_plan(_files(), base_url=BASE)
    for name in ARTIFACT_FILES:
        assert (tmp_path / name).read_bytes() == first["artifacts"][name].encode("utf-8")
    assert write_github_pages_deploy_plan(str(tmp_path), base_url=BASE) == first


@pytest.mark.parametrize("name", ["leak.txt", "robots.txt"])
def test_write_rejects_symlinks_before_writing(tmp_path, name):
    site = tmp_path / "site"
    site.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("private")
    (site / name).symlink_to(outside)

    with pytest.raises(ValueError, match="symbolic links"):
        write_github_pages_deploy_plan(site, base_url=BASE)
    assert outside.read_text() == "private"
    assert not (site / ".nojekyll").exists()


def test_write_requires_directory(tmp_path):
    with pytest.raises(ValueError, match="site_dir"):
        write_github_pages_deploy_plan(tmp_path / "missing", base_url=BASE)
