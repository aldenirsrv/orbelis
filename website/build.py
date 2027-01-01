"""Build static Orbelis product and documentation pages from repository Markdown."""

from __future__ import annotations

import argparse
import html
import posixpath
import re
import shutil
from pathlib import Path
from urllib.parse import quote, urlsplit, urlunsplit

from markdown_it import MarkdownIt

SITE = Path(__file__).resolve().parent
ROOT = SITE.parent
OUTPUT = SITE / "dist"
REPO = "https://github.com/aldenirsrv/orbelis"

PAGES = [
    ("README.md", "index.html", "Get started"),
    ("docs/api.md", "api.html", "API reference"),
    ("docs/integrations.md", "integrations.html", "Integrations"),
    ("examples/grafana/README.md", "dashboards.html", "Dashboards"),
    ("SECURITY.md", "security.html", "Security"),
    ("CONTRIBUTING.md", "contributing.html", "Contributing"),
    ("CHANGELOG.md", "changelog.html", "Changelog"),
]
ROUTES = {source: target for source, target, _ in PAGES}


def slugify(text: str) -> str:
    return re.sub(r"[^\w-]", "", re.sub(r"\s+", "-", text.strip().lower())).strip("-")


def link_for(source: str, href: str) -> str:
    """Preserve web links and rewrite repository-relative documentation links."""
    url = urlsplit(href)
    if url.scheme or url.netloc or not url.path or url.path.startswith("/"):
        return href
    repo_path = posixpath.normpath(posixpath.join(posixpath.dirname(source), url.path))
    if repo_path in ROUTES:
        return urlunsplit(("", "", ROUTES[repo_path], url.query, url.fragment))
    if repo_path.startswith("../"):
        raise ValueError(f"Link escapes repository: {source}: {href}")
    mode = "tree" if (ROOT / repo_path).is_dir() else "blob"
    return urlunsplit(
        (
            "https",
            "github.com",
            f"/aldenirsrv/orbelis/{mode}/main/{quote(repo_path)}",
            url.query,
            url.fragment,
        )
    )


def render(source: str, target: str, title: str) -> str:
    md = MarkdownIt("commonmark", {"html": False}).enable("table")
    markdown = (ROOT / source).read_text(encoding="utf-8")
    # The published release predates this website; present the current release status.
    markdown = (
        markdown.replace("initial alpha release candidate", "initial alpha release")
        .replace(
            "Version 0.1.0 is an initial release candidate",
            "Version 0.1.0 is an initial alpha release",
        )
        .replace("## 0.1.0 — unreleased", "## 0.1.0 — 2026-12-30")
        .replace(
            "Apache-2.0 release candidate; no public distribution published yet.",
            "Apache-2.0 alpha release published to PyPI.",
        )
    )
    tokens = md.parse(markdown)
    headings: list[tuple[str, str, str]] = []
    seen: dict[str, int] = {}
    for index, token in enumerate(tokens):
        if token.type == "heading_open":
            heading = tokens[index + 1].content
            base = slugify(heading)
            seen[base] = seen.get(base, 0) + 1
            identifier = base if seen[base] == 1 else f"{base}-{seen[base]}"
            token.attrSet("id", identifier)
            if token.tag in {"h2", "h3"}:
                headings.append((token.tag, identifier, heading))
        if token.children:
            for child in token.children:
                if child.type == "link_open":
                    href = child.attrGet("href")
                    if href:
                        child.attrSet("href", link_for(source, href))
    content = md.renderer.render(tokens, md.options, {})
    content = content.replace("<table>", '<div class="table-scroll"><table>').replace(
        "</table>", "</table></div>"
    )
    # Badges on the PyPI README are replaced with a local, accessible release notice.
    if source == "README.md":
        content = re.sub(
            r"<p>\s*<a href=\"https://www.python.org/\"><img.*?</p>",
            "",
            content,
            count=1,
            flags=re.S,
        )
    nav = "".join(
        '<a data-doc-link href="{}"{}>{}</a>'.format(
            dest, ' aria-current="page"' if dest == target else "", html.escape(label)
        )
        for _, dest, label in PAGES
    )
    toc = "".join(
        f'<a class="{"sub" if tag == "h3" else ""}" href="#{identifier}">{html.escape(heading)}</a>'
        for tag, identifier, heading in headings
    )
    notice = (
        '<div class="doc-notice">You are reading the initial 0.1.0 alpha documentation. '
        'The package is <a href="https://pypi.org/project/orbelis/0.1.0/">available on PyPI</a>. '
        "Validate your workload and integration before production adoption.</div>"
    )
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)} | Orbelis Documentation</title>
<meta name="description" content="{html.escape(title)} for Orbelis, open-source Python instrumentation.">
<link rel="icon" href="../assets/mark.svg" type="image/svg+xml"><link rel="stylesheet" href="../assets/site.css"><script src="../assets/site.js" defer></script></head>
<body class="doc-body"><a class="skip" href="#main">Skip to content</a>
<header class="header"><div class="wrap nav"><a class="brand" href="../"><img src="../assets/mark.svg" alt="" width="34" height="34"><span>orbelis<span class="brand-dot">.</span></span></a>
<button class="mobile-menu" aria-expanded="false" aria-controls="nav-links">Menu</button>
<nav id="nav-links" aria-label="Main navigation"><a href="../#features">Features</a><a href="../#architecture">Architecture</a><a href="../#integrations">Integrations</a><a href="./" aria-current="page">Docs</a><a class="nav-github" href="{REPO}">GitHub ↗</a></nav></div></header>
<div class="docs-layout"><aside class="doc-sidebar"><label for="docs-filter">Find a documentation page</label><input type="search" id="docs-filter" placeholder="Filter pages…" autocomplete="off"><h4>Documentation</h4>{nav}</aside>
<main id="main" class="doc-main"><div class="docs-tools"><span><a href="../">Orbelis</a> / Documentation / {html.escape(title)}</span><button id="theme-toggle" aria-pressed="false">Dark mode</button></div>{notice}{content}</main>
<aside class="doc-toc" aria-label="Page contents"><h4>On this page</h4>{toc}</aside></div>
<footer><div class="wrap footer-bottom"><span>© 2026 Aldenir Flauzino · Apache 2.0</span><span><a href="{REPO}">GitHub</a> · <a href="https://pypi.org/project/orbelis/">PyPI</a> · <a href="../">Home</a></span></div></footer></body></html>
"""


def build() -> None:
    OUTPUT.mkdir(exist_ok=True)
    shutil.copy2(SITE / "index.html", OUTPUT / "index.html")
    shutil.copytree(SITE / "assets", OUTPUT / "assets", dirs_exist_ok=True)
    doc_dir = OUTPUT / "docs"
    doc_dir.mkdir(exist_ok=True)
    for source, target, title in PAGES:
        (doc_dir / target).write_text(render(source, target, title), encoding="utf-8")
    (OUTPUT / ".nojekyll").touch()
    print(f"Built {len(PAGES) + 1} pages in {OUTPUT}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    build()
