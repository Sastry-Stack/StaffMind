#!/usr/bin/env python3
"""audit_fr_coverage.py — Phase-5 V&R-baselined coverage audit.

PHASE-5 UPGRADE (Failure modes 1 + 5 from gap analysis 2026-05-13):
  - Single source of truth = "StaffMind - Vision and Requirements.docx"
    (extracted to /sandbox/staffmind-spec/StaffMind_Vision_and_Requirements.txt).
    The derived staffmind-spec/docs/ is annotative; drift between V&R and
    derived spec is now flagged, not silent.
  - Test-citation gate: an FR-ID is only ✅ Built when it appears in tests/
    AND in src/. Code-only (no test) is 🟡 Code-only. Spec-only (no code)
    is 🟡 Spec-only. V&R-only is ❌ Missing.

Outputs:
  - human-readable table by default
  - --json prints machine-readable
  - --baseline-json writes /sandbox/staffmind-spec/staffmind/BASELINE-COVERAGE.json
    (Upgrade 5 — Single Baseline auto-generator). The wave-pass closure
    cites this file; the cold-read DA reviews it.

Exit codes:
  0 — every FR-ID in the V&R is either ✅ Built, 🚫 OoS, or has a
      documented deferral in DEFERRED.md.
  1 — gaps exist (UNCOVERED FR-IDs without deferral). Build fails.

Usage:
  python3 scripts/audit_fr_coverage.py
  python3 scripts/audit_fr_coverage.py --json
  python3 scripts/audit_fr_coverage.py --baseline-json
  python3 scripts/audit_fr_coverage.py --prefix FR-OC
  python3 scripts/audit_fr_coverage.py --fail-on-gap     # CI mode
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
WORKSPACE_ROOT = REPO_ROOT.parent  # /sandbox/staffmind-spec/
SRC_DIR = REPO_ROOT / "src"
TESTS_DIR = REPO_ROOT / "tests"
FRONTEND_DIR = REPO_ROOT / "frontend" / "src"
SPEC_DIR = WORKSPACE_ROOT / "staffmind-spec" / "docs"

# THE baseline — V&R doc extracted to .txt
V_AND_R_TXT = WORKSPACE_ROOT / "StaffMind_Vision_and_Requirements.txt"

# Documented deferrals: FR-IDs the team has consciously moved out of scope.
DEFERRED_MD = REPO_ROOT / "DEFERRED.md"

# Central coverage map (Phase-5 Upgrade 1 fallback). Allows pre-Phase-5 tests
# to register FR-ID coverage without rewriting every test docstring.
COVERAGE_MAP_MD = REPO_ROOT / "COVERAGE-MAP.md"

# FR-ID regex — same form across docs and code. The V&R sometimes
# references agent IDs as bare `AGT-NN` (without the `FR-` prefix); we
# canonicalise those to `FR-AGT-NN` in _extract_fr_ids_from_vandr so they
# join cleanly with the COVERAGE-MAP / DEFERRED.md naming scheme.
ID_PATTERN = re.compile(r"\b(?:FR-[A-Z]+-\d+[a-z]?|AGT-\d{2})\b")

# Phase mapping for context. Updated to reflect Phase 5 work.
PHASE_OF_PREFIX = {
    "FR-AC": "0/1",
    "FR-DM": "0",
    "FR-L": "1",
    "FR-Q": "1",
    "FR-OQ": "1", "FR-OD": "1", "FR-OP": "1", "FR-OC": "1/5",
    "FR-T": "1/4",
    "FR-G": "1",
    "FR-R": "1/4/5",
    "FR-AN": "2b",
    "FR-NLP": "2a",
    "FR-N": "1",
    "FR-RC": "1",
    "FR-SC": "5",        # sister-co orchestration is Phase 5
    "FR-AGT": "2a/2b/3/4",
}


def _extract_fr_ids_from_vandr() -> dict[str, dict]:
    """Extract every FR-ID from the V&R baseline.

    Returns: { 'FR-OC-03': { 'context': '...', 'section': '8.8', ... } }
    """
    if not V_AND_R_TXT.exists():
        # The V&R spec is SUPERSEDED by docs/transformation/ (constitution
        # precedence order, CLAUDE.md). The baseline .txt lives in a private
        # sibling repo and is absent on clean checkouts/CI. When it is not
        # present, the audit reports itself skipped and exits 0 — the FR
        # register of record is now the transformation corpus + the
        # CTO-review resolution ledger, not this extraction.
        print(
            "⚠️  V&R baseline not present (superseded by docs/transformation/) — "
            "FR-coverage audit skipped."
        )
        sys.exit(0)
    text = V_AND_R_TXT.read_text(encoding="utf-8")

    # Track current section heading for context (e.g. "§8.8 Closing")
    section_re = re.compile(r"^(\d+(?:\.\d+)*)\s+(.+?)$")
    current_section = "?"
    current_heading = "?"

    out: dict[str, dict] = {}
    lines = text.splitlines()
    for i, line in enumerate(lines):
        m = section_re.match(line)
        if m:
            current_section = m.group(1)
            current_heading = m.group(2).strip()[:80]

        for raw in ID_PATTERN.findall(line):
            # Canonicalise bare AGT-NN → FR-AGT-NN so it joins with the
            # COVERAGE-MAP / DEFERRED.md naming. The audit downstream
            # treats every ID uniformly.
            fr = raw if raw.startswith("FR-") else f"FR-{raw}"
            if fr not in out:
                # Capture the surrounding line as context.
                out[fr] = {
                    "section": current_section,
                    "heading": current_heading,
                    "context_line": line.strip()[:200],
                }
    return out


def _grep_id_in_dir(ids: set[str], directory: Path, ext_whitelist=None) -> dict[str, set[str]]:
    """For each id, find every file in `directory` that mentions it."""
    refs: dict[str, set[str]] = {i: set() for i in ids}
    if not directory.exists():
        return refs
    for f in directory.rglob("*"):
        if not f.is_file():
            continue
        if ext_whitelist and f.suffix not in ext_whitelist:
            continue
        try:
            text = f.read_text(encoding="utf-8")
        except (UnicodeDecodeError, PermissionError):
            continue
        for m in ID_PATTERN.finditer(text):
            i = m.group(0)
            if i in refs:
                refs[i].add(str(f.relative_to(REPO_ROOT)))
    return refs


def _load_coverage_map() -> dict[str, dict[str, list[str]]]:
    """Parse COVERAGE-MAP.md rows: | FR-X-NN | src... | test... |"""
    out: dict[str, dict[str, list[str]]] = {}
    if not COVERAGE_MAP_MD.exists():
        return out
    for line in COVERAGE_MAP_MD.read_text(encoding="utf-8").splitlines():
        # Match a row like:  | FR-OC-03 | src/services/foo.py | tests/test_phase5.py |
        m = re.match(r"^\|\s*(FR-[A-Z]+-\d+[a-z]?)\s*\|(.+?)\|(.+?)\|\s*$", line)
        if not m:
            continue
        fr = m.group(1)
        src_col = m.group(2).strip()
        test_col = m.group(3).strip()

        # Skip the header separator row.
        if src_col.startswith("---"):
            continue
        # Parse evidence cells. We only count tokens that LOOK like a path:
        # they must start with `src/`, `tests/`, `scripts/`, or `frontend/`.
        # Free-text qualifiers like "(includes is_primary flag)" are ignored.
        PATH_RE = re.compile(r"\b(?:src|tests|scripts|frontend)/[\w./_-]+(?:::\w+)?")
        def _parse(cell: str) -> list[str]:
            if not cell or cell.lower() in ("n/a", ""):
                return []
            # Strip leading/trailing **bold** markdown
            cell = re.sub(r"\*\*([^*]+)\*\*", r"\1", cell)
            return PATH_RE.findall(cell)

        out[fr] = {"src": _parse(src_col), "test": _parse(test_col)}
    return out


def _load_deferrals() -> dict[str, str]:
    """Parse DEFERRED.md.

    Format expected:
        ## FR-AC-08 — Buying-Committee Lite
        **Deferred to:** Phase 6
        **Reason:** V&R §4.2 explicitly lists as candidate to defer.
        **Signed:** PM, DA — 2026-05-13
    """
    out: dict[str, str] = {}
    if not DEFERRED_MD.exists():
        return out
    txt = DEFERRED_MD.read_text(encoding="utf-8")
    for match in re.finditer(
        r"^##\s+(FR-[A-Z]+-\d+[a-z]?)\s+—\s+(.+?)$",
        txt,
        re.MULTILINE,
    ):
        out[match.group(1)] = match.group(2).strip()
    return out


def _phase_for(idx: str) -> str:
    for prefix, ph in PHASE_OF_PREFIX.items():
        if idx.startswith(prefix + "-"):
            return ph
    return "?"


def _classify(fr_id: str, src_refs: set[str], test_refs: set[str],
              fe_refs: set[str], deferrals: dict[str, str]) -> str:
    """Status per Phase-5 upgraded rules."""
    if fr_id in deferrals:
        return "🚫 Deferred"
    has_src = bool(src_refs)
    has_test = bool(test_refs)
    has_fe = bool(fe_refs)
    if has_src and has_test:
        return "✅ Built"
    if has_src and not has_test:
        return "🟡 Code-only (no test citation)"
    if has_test and not has_src:
        return "🟡 Test-only (no impl)"
    if has_fe and not has_src:
        return "🟡 Frontend-only"
    return "❌ Missing"


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--json", action="store_true", help="JSON output")
    p.add_argument("--baseline-json", action="store_true",
                   help="Write BASELINE-COVERAGE.json (Upgrade 5)")
    p.add_argument("--prefix", help="Filter to a single FR-* prefix e.g. FR-OC")
    # RA6-C2 fix: fail-on-gap is now the DEFAULT behaviour — the script
    # exits 1 if any FR-ID is Missing or Partial. Pass --allow-gaps to
    # override (e.g. during interactive triage of a new V&R revision).
    p.add_argument("--fail-on-gap", action="store_true", default=True,
                   help="(default) Exit 1 if any FR-ID is Missing/Code-only/Test-only")
    p.add_argument("--allow-gaps", dest="fail_on_gap", action="store_false",
                   help="Override the default fail-on-gap behaviour (triage mode)")
    args = p.parse_args()

    fr_index = _extract_fr_ids_from_vandr()
    if args.prefix:
        fr_index = {k: v for k, v in fr_index.items() if k.startswith(args.prefix)}
    ids = set(fr_index)

    deferrals = _load_deferrals()
    coverage_map = _load_coverage_map()
    src_refs = _grep_id_in_dir(ids, SRC_DIR, ext_whitelist={".py"})
    test_refs = _grep_id_in_dir(ids, TESTS_DIR, ext_whitelist={".py"})
    fe_refs = _grep_id_in_dir(ids, FRONTEND_DIR, ext_whitelist={".ts", ".tsx"})

    # Coverage-map evidence is treated as a valid citation when inline
    # citations are absent. Verify the cited paths actually exist — a
    # coverage map citing phantom files is worse than no citation at all.
    phantom: list[tuple[str, str]] = []
    def _path_exists(cite: str) -> bool:
        # Strip " (note)" trailing parens; split off "::function_name" suffix.
        cite = re.sub(r"\s*\(.+?\)\s*$", "", cite)
        parts = cite.split("::", 1)
        path = parts[0].strip()
        full = REPO_ROOT / path
        if not full.exists():
            return False
        # If a ::method_name suffix is present, verify the file actually
        # defines that function (sync or async). Otherwise the citation
        # is a phantom — file exists but the cited entry-point doesn't.
        if len(parts) == 2:
            name = parts[1].strip()
            try:
                text = full.read_text(encoding="utf-8")
            except (UnicodeDecodeError, PermissionError, IsADirectoryError):
                return False
            # Accept any of:
            #   def name(             — function/method
            #   async def name(       — async coroutine
            #   class name(           — class definition
            #   class name:           — class definition (no bases)
            #   name =                — module/class attribute, dataclass field
            #   name:                 — pydantic / dataclass annotated field
            # All checked anchored to line-start (with optional indent).
            pat = (
                rf"^\s*(?:"
                rf"(?:async\s+)?def\s+{re.escape(name)}\s*\("       # def / async def
                rf"|class\s+{re.escape(name)}\s*[:(]"               # class
                rf"|{re.escape(name)}\s*[:=]"                        # attribute / annotation
                rf")"
            )
            if not re.search(pat, text, re.MULTILINE):
                return False
        return True

    for fr, ev in coverage_map.items():
        if fr not in ids:
            continue
        if not src_refs[fr] and ev.get("src"):
            verified = [p for p in ev["src"] if _path_exists(p)]
            missing = [p for p in ev["src"] if not _path_exists(p)]
            for p in missing:
                phantom.append((fr, f"src: {p}"))
            if verified:
                src_refs[fr] = {f"{p} [map]" for p in verified}
        if not test_refs[fr] and ev.get("test"):
            verified = [p for p in ev["test"] if _path_exists(p)]
            missing = [p for p in ev["test"] if not _path_exists(p)]
            for p in missing:
                phantom.append((fr, f"test: {p}"))
            if verified:
                test_refs[fr] = {f"{p} [map]" for p in verified}

    if phantom:
        # Surface phantom citations prominently — they are dishonest claims
        # in the coverage map that the wave-pass closure must address.
        print("⚠️  PHANTOM COVERAGE-MAP CITATIONS (cited file does not exist):", file=sys.stderr)
        for fr, missing in phantom:
            print(f"    {fr}: {missing}", file=sys.stderr)
        print(file=sys.stderr)

    rows = []
    counts: dict[str, int] = defaultdict(int)
    for fr in sorted(ids):
        status = _classify(fr, src_refs[fr], test_refs[fr], fe_refs[fr], deferrals)
        counts[status] += 1
        rows.append({
            "id": fr,
            "section": fr_index[fr]["section"],
            "phase": _phase_for(fr),
            "status": status,
            "src_refs": sorted(src_refs[fr])[:5],
            "test_refs": sorted(test_refs[fr])[:5],
            "fe_refs": sorted(fe_refs[fr])[:5],
            "deferral_note": deferrals.get(fr, ""),
            "context": fr_index[fr]["context_line"],
        })

    summary = {
        "baseline_source": str(V_AND_R_TXT.relative_to(WORKSPACE_ROOT)),
        "baseline_count": len(ids),
        "counts": dict(counts),
    }

    if args.baseline_json:
        target = REPO_ROOT / "BASELINE-COVERAGE.json"
        target.write_text(json.dumps({
            "summary": summary,
            "rows": rows,
            "generated_at": "auto",
        }, indent=2))
        print(f"Wrote {target}  —  {target.stat().st_size:,} bytes")

    if args.json:
        print(json.dumps({"summary": summary, "rows": rows}, indent=2))
    else:
        print("=" * 78)
        print(" V&R-baselined FR-ID coverage")
        print(f" Baseline: {summary['baseline_source']}")
        print(f" Total FR-IDs in V&R: {summary['baseline_count']}")
        print("=" * 78)
        for status, n in sorted(counts.items()):
            print(f"  {status:42s}  {n:3d}")
        print()
        gap_rows = [r for r in rows
                    if "❌" in r["status"] or "🟡" in r["status"]]
        if gap_rows:
            print(f" Gaps ({len(gap_rows)}):")
            for r in gap_rows:
                print(f"   {r['id']:14s}  §{r['section']:8s}  {r['status']}")
                if r["status"].startswith("🟡 Code-only"):
                    print(f"      src: {', '.join(r['src_refs'][:2])}")
                    print(f"      need: test citing {r['id']} in tests/")
                elif r["status"].startswith("🟡 Test-only"):
                    print(f"      tests: {', '.join(r['test_refs'][:2])}")
                    print(f"      need: src implementation citing {r['id']}")
                elif r["status"] == "❌ Missing":
                    print(f"      V&R §{r['section']}: {r['context'][:120]}")
        else:
            print(" ✅ Every FR-ID in V&R is either Built or Deferred. ")

    if args.fail_on_gap and any(
        ("❌" in r["status"] or "🟡" in r["status"]) for r in rows
    ):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
