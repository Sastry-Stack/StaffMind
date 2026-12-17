
from __future__ import annotations

import pathlib
import re

import pytest

_ROOT = pathlib.Path(__file__).resolve().parents[1]
_repo_present = (_ROOT.parent / "frontend" / "src").is_dir() and (_ROOT / "src").is_dir()
_needs_repo = pytest.mark.skipif(
    not _repo_present,
    reason="repo root not on disk (container image ships src/ + tests/ only) — "
           "this tripwire is checked in CI, which runs against the full checkout",
)

RETIRED = (
    "Bizz" "Buzz",
    "Nex" "us",
    "Can" "dor",
    "Revenue" " OS",
    "Mudila",
)

_EXEMPT = {
    "test_brand_consistency.py",
    "brand.ts",
    "BRAND.md",
}


_TRIPLE = re.compile(r'"""|\'\'\'')


def _code_lines(path: pathlib.Path):
    try:
        text = path.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError):
        return
    in_doc = False
    for i, line in enumerate(text.splitlines(), start=1):
        marks = len(_TRIPLE.findall(line))
        stripped = line.strip()
        if in_doc:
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
    hits = _scan(_ROOT.parent / "frontend" / "src", (".ts", ".tsx", ".css", ".html"))
    assert not hits, (
        "Retired product name(s) still in frontend source. The product is "
        "StaffMind — import BRAND_NAME from '@/lib/brand' rather than writing a "
        "literal:\n  " + "\n  ".join(hits)
    )


@_needs_repo
def test_no_retired_product_name_in_backend_source():
    hits = _scan(_ROOT / "src", (".py",))
    assert not hits, (
        "Retired product name(s) still in backend source. The product is "
        "StaffMind — use BRAND_NAME from src.notifications.templates:\n  "
        + "\n  ".join(hits)
    )


@_needs_repo
def test_the_index_html_titles_the_product_correctly():
    html = (_ROOT.parent / "frontend" / "index.html").read_text(encoding="utf-8")
    assert "<title>StaffMind" in html
    for name in RETIRED:
        assert name not in html, f"{name!r} still in index.html"


@_needs_repo
def test_the_brand_constant_is_the_only_definition():
    brand = (_ROOT.parent / "frontend" / "src" / "lib" / "brand.ts").read_text(encoding="utf-8")
    assert "export const BRAND_NAME = 'StaffMind';" in brand

    for rel in ("frontend/src/hooks/useDocumentTitle.ts",
                "frontend/src/components/layout/AppLayout.tsx"):
        src = (_ROOT.parent / rel).read_text(encoding="utf-8")
        assert "lib/brand" in src, f"{rel} must take the brand from lib/brand"
        assert "'StaffMind'" not in src, (
            f"{rel} hardcodes the brand instead of importing it — that is exactly "
            "how the tab title ended up defined in two places."
        )
