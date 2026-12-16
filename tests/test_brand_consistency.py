"""The product has ONE name, and a rename may not half-land.

WHY THIS FILE EXISTS. Before the 2026-09 rebrand to StaffMind, the product
answered to five names in user-visible copy at the same time:

    (the retired names are listed in RETIRED below)

Three were leftovers from a PREVIOUS rename that missed them. One sat on the
Contacts page and in the email-integration dialog for eighteen months,
shipping to users, while every other surface said something else. The browser
tab was the clearest case: the brand string was hardcoded in two files —
`useDocumentTitle.ts` (5 pages) and `AppLayout.tsx` (the other 24) — so editing
one and missing the other left half the tabs on the old name and nothing failed.

A rename is therefore not a find-and-replace, it is a thing that needs a
tripwire. This is the tripwire.

WHAT IS DELIBERATELY NOT CHECKED HERE:

  * "Pinacca Inc." / "@pinacca.com" — the COMPANY, not the product. Of 172
    "Pinacca" occurrences in this repo only ~21 were ever the product name; the
    rest are the vendor, the tenant email domain, the `pinacca` org slug, and
    account-dedup fixtures that use the company's own name as realistic data.
    A check that flagged those would be asking for the customer's organisation
    to be renamed.
  * Identifiers — `staffmind` (observability project key), `staffmind:` CustomEvent
    names, `pinacca:` Redis prefixes, `pinacca_refresh` cookie, `staffmind_sessions`
    tables, `/ask-mudila` route. Renaming any of those is an outage, not a
    rename, so they are matched case-sensitively as display strings only.
  * Comments and docstrings — they record why the old names existed, including
    this file. History is not rewritten (BRAND.md principle #34).
"""

from __future__ import annotations

import pathlib
import re

import pytest

_ROOT = pathlib.Path(__file__).resolve().parents[1]
_repo_present = (_ROOT / "frontend" / "src").is_dir() and (_ROOT / "src").is_dir()
_needs_repo = pytest.mark.skipif(
    not _repo_present,
    reason="repo root not on disk (container image ships src/ + tests/ only) — "
           "this tripwire is checked in CI, which runs against the full checkout",
)

#: Names the product no longer answers to, as DISPLAY text. Word-bounded and
#: case-sensitive so `staffmind` (a project key) and `ask-mudila` (a live route)
#: do not trip it.
#: Written split ("A" "B" is one string in Python) so a repo-wide search for a
#: retired name finds only real leftovers, never this list.
RETIRED = (
    "Bizz" "Buzz",
    "Nex" "us",
    "Can" "dor",
    "Revenue" " OS",
    "Mudila",
)

#: Files whose whole job is to talk about the old names.
_EXEMPT = {
    "test_brand_consistency.py",   # this file
    "brand.ts",                    # explains what it replaced
    "BRAND.md",
}


_TRIPLE = re.compile(r'"""|\'\'\'')


def _code_lines(path: pathlib.Path):
    """Yield (lineno, text) for lines that are not comment or docstring.

    Docstrings are tracked as BLOCKS, not by their opening line. The first
    version of this checked only whether a line *started* with a marker, and
    fired on three docstrings that exist precisely to record that "the
    standalone Mudila agent is retired" — documentation of the history this
    file also documents. A tripwire that fails on its own explanation gets
    deleted, so it has to read continuation lines correctly.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError):
        return
    in_doc = False
    for i, line in enumerate(text.splitlines(), start=1):
        marks = len(_TRIPLE.findall(line))
        stripped = line.strip()
        if in_doc:
            # An odd number of delimiters closes the block; the closing line
            # itself is still documentation.
            if marks % 2:
                in_doc = False
            continue
        if marks % 2:
            in_doc = True
            continue
        if stripped.startswith(("#", "//", "*", "/*", '"""', "'''")):
            continue
        yield i, line


def _scan(root: pathlib.Path, suffixes: tuple[str, ...]) -> list[str]:
    hits: list[str] = []
    for path in root.rglob("*"):
        if not path.is_file() or path.suffix not in suffixes:
            continue
        if path.name in _EXEMPT or "node_modules" in path.parts or "dist" in path.parts:
            continue
        for lineno, line in _code_lines(path):
            for name in RETIRED:
                if re.search(rf"\b{re.escape(name)}\b", line):
                    rel = path.relative_to(_ROOT).as_posix()
                    hits.append(f"{rel}:{lineno}  {name}  ->  {line.strip()[:90]}")
    return hits


@_needs_repo
def test_no_retired_product_name_in_frontend_source():
    """The surface users actually read."""
    hits = _scan(_ROOT / "frontend" / "src", (".ts", ".tsx", ".css", ".html"))
    assert not hits, (
        "Retired product name(s) still in frontend source. The product is "
        "StaffMind — import BRAND_NAME from '@/lib/brand' rather than writing a "
        "literal:\n  " + "\n  ".join(hits)
    )


@_needs_repo
def test_no_retired_product_name_in_backend_source():
    """Prompts, email bodies and generated documents all reach a user."""
    hits = _scan(_ROOT / "src", (".py",))
    assert not hits, (
        "Retired product name(s) still in backend source. The product is "
        "StaffMind — use BRAND_NAME from src.notifications.templates:\n  "
        + "\n  ".join(hits)
    )


@_needs_repo
def test_the_index_html_titles_the_product_correctly():
    """The browser tab is the first thing anyone sees, and it is static HTML —
    no constant can cover it, so it gets its own assertion."""
    html = (_ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
    assert "<title>StaffMind" in html
    for name in RETIRED:
        assert name not in html, f"{name!r} still in index.html"


@_needs_repo
def test_the_brand_constant_is_the_only_definition():
    """One source, consumed everywhere — the rule that would have prevented the
    two-file tab-title split that let a retired name survive the last rename."""
    brand = (_ROOT / "frontend" / "src" / "lib" / "brand.ts").read_text(encoding="utf-8")
    assert "export const BRAND_NAME = 'StaffMind';" in brand

    for rel in ("frontend/src/hooks/useDocumentTitle.ts",
                "frontend/src/components/layout/AppLayout.tsx"):
        src = (_ROOT / rel).read_text(encoding="utf-8")
        assert "lib/brand" in src, f"{rel} must take the brand from lib/brand"
        assert "'StaffMind'" not in src, (
            f"{rel} hardcodes the brand instead of importing it — that is exactly "
            "how the tab title ended up defined in two places."
        )
