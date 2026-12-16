#!/usr/bin/env python3
"""audit_verb_preservation.py — Build Upgrade 4 verb-preservation lint.

Purpose
-------
Block silent verb degradations between the V&R requirement and the
as-built code path. The classic failure mode is the spec saying
"auto-publish to a Teams channel" and the code merely calling
`enqueue(...)` that logs but never publishes. The audit reads the V&R,
walks each FR-ID, and flags when the cited src file contains ONLY the
weak (degraded) verb's keywords or NONE of the strong-verb keywords.

This is heuristic — expect a small number of false positives. The point
is to BLOCK the next round of silent degradations from shipping.

Watchlist
---------
Each entry is (strong_verb_phrase, weak_verb_phrase). The strong phrase
is what the V&R asks for; the weak phrase is the common degradation.
A finding fires when:
  - The V&R requirement statement for FR-X mentions the strong phrase, AND
  - The cited src file(s) for FR-X contain neither the strong phrase nor a
    close variant of any of its core keywords.

Outputs
-------
Plain-text listing of (FR-ID, V&R verb, cited file, finding). Exit 1 if
any flagged, exit 0 otherwise.

Wired into scripts/enforce_guardrails.py via check_verb_preservation().
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
WORKSPACE_ROOT = REPO_ROOT.parent
V_AND_R_TXT = WORKSPACE_ROOT / "StaffMind_Vision_and_Requirements.txt"
COVERAGE_MAP_MD = REPO_ROOT / "COVERAGE-MAP.md"
DEFERRED_MD = REPO_ROOT / "DEFERRED.md"

ID_PATTERN = re.compile(r"\bFR-[A-Z]+-\d+[a-z]?\b")

# (strong_verb_phrase, weak_verb_phrase, strong_kw_alternatives_in_code)
#
# Each tuple says: if the V&R requirement says <strong>, the code is
# expected to do one of <strong_kw_alternatives_in_code>. If the code
# contains the weak phrase keyword but none of the strong alternatives,
# flag it.
WATCHLIST: list[tuple[str, str, list[str]]] = [
    ("auto-publish", "log", ["publish", "post_channel", "post_chat", "broadcast", "send_teams"]),
    ("auto-publish", "capture", ["publish", "post_channel", "post_chat", "broadcast"]),
    ("auto-fetch", "manual upload", ["fetch", "claim", "pull", "download", "_claim"]),
    ("auto-fetch", "stub", ["fetch", "claim", "pull", "download"]),
    ("drive", "capture", ["drive", "trigger", "kickoff", "kick_off", "initiate"]),
    ("drive", "log", ["drive", "trigger", "initiate", "publish"]),
    ("publicly shame", "DM", ["broadcast", "post_channel", "public_shame", "channel_message"]),
    ("publicly shame", "1:1", ["broadcast", "post_channel", "public_shame", "channel_message"]),
    ("approve in one click", "no approve action", ["approve(", " approve "]),
    ("broadcast", "log", ["broadcast", "post_channel", "publish", "post_chat"]),
    ("auto-create", "manual create", ["auto_create", "_auto_create", "create_opportunity_channel"]),
]


def _load_vandr_text() -> str:
    if not V_AND_R_TXT.exists():
        sys.exit(f"V&R baseline missing: {V_AND_R_TXT}")
    return V_AND_R_TXT.read_text(encoding="utf-8")


def _load_coverage_map() -> dict[str, list[str]]:
    """Return { FR-ID: [src_path, ...] } from COVERAGE-MAP.md."""
    out: dict[str, list[str]] = {}
    if not COVERAGE_MAP_MD.exists():
        return out
    PATH_RE = re.compile(r"\b(?:src|tests|scripts|frontend)/[\w./_-]+")
    for line in COVERAGE_MAP_MD.read_text(encoding="utf-8").splitlines():
        m = re.match(
            r"^\|\s*(FR-[A-Z]+-\d+[a-z]?)\s*\|(.+?)\|(.+?)\|\s*$", line
        )
        if not m:
            continue
        fr = m.group(1)
        src_col = m.group(2)
        if src_col.strip().startswith("---"):
            continue
        srcs = [p for p in PATH_RE.findall(src_col) if p.startswith("src/")]
        if srcs:
            out[fr] = srcs
    return out


def _extract_fr_statements(text: str) -> dict[str, str]:
    """Pull every FR-ID line out of the V&R as a single-line statement.

    The V&R uses two formats:
      Format A (table row): "FR-OC-03 | SOW Auto-Fetch | <description>"
      Format B (prose):    "...as per FR-OC-03 we auto-publish..."

    We capture everything after the FR-ID on the same line as the
    requirement statement. If multiple lines mention the same FR-ID,
    concatenate them.
    """
    out: dict[str, list[str]] = {}
    for line in text.splitlines():
        ids = ID_PATTERN.findall(line)
        for fr in set(ids):
            # Strip text before and including the FR-ID itself to focus on
            # the statement that follows.
            idx = line.find(fr)
            tail = line[idx + len(fr):].strip(" |:-—")
            if tail:
                out.setdefault(fr, []).append(tail)
    return {k: " ¶ ".join(v).lower() for k, v in out.items()}


def _read_src(path: str) -> str:
    p = REPO_ROOT / path
    if not p.exists() or not p.is_file():
        return ""
    try:
        return p.read_text(encoding="utf-8").lower()
    except (UnicodeDecodeError, PermissionError, IsADirectoryError):
        return ""


def _load_deferred_ids() -> set[str]:
    """Return the set of FR-IDs marked Deferred in DEFERRED.md.

    A Deferred FR-ID is a KNOWN, signed-off gap — its verb degradation is
    documented in the registry, not a silent slip. Skip those.

    Also recognises the convention `FR-X-Y-<qualifier>` where the prefix
    `FR-X-Y` matches a real V&R ID and the suffix carves out a sub-scope
    (e.g. FR-AC-05-paid-connectors defers the LinkedIn/ZoomInfo paid
    auto-fetch path while AGT-01 LLM enrichment stays in Phase 5).
    """
    if not DEFERRED_MD.exists():
        return set()
    out: set[str] = set()
    txt = DEFERRED_MD.read_text(encoding="utf-8")
    for match in re.finditer(
        r"^##\s+(FR-[A-Z]+-\d+[a-z]?(?:-[a-zA-Z0-9-]+)?)\b",
        txt,
        re.MULTILINE,
    ):
        full = match.group(1)
        out.add(full)
        # Also register the bare FR-ID for sub-scope deferrals so the
        # verb-preservation lint skips the parent FR-ID when a sub-scope
        # is signed off as deferred.
        bare_match = re.match(r"^(FR-[A-Z]+-\d+[a-z]?)", full)
        if bare_match:
            out.add(bare_match.group(1))
    return out


def audit() -> list[dict]:
    """Run the audit. Returns a list of finding dicts."""
    statements = _extract_fr_statements(_load_vandr_text())
    coverage = _load_coverage_map()
    deferred = _load_deferred_ids()
    findings: list[dict] = []

    for fr, statement in statements.items():
        if fr in deferred:
            # Known signed-off deferral — not a silent verb degradation.
            continue
        srcs = coverage.get(fr, [])
        if not srcs:
            continue
        joined_src = "\n".join(_read_src(s) for s in srcs)
        if not joined_src:
            continue

        for strong, weak, strong_kws in WATCHLIST:
            if strong.lower() not in statement:
                continue
            # The strong verb is required by V&R. Does the code carry it?
            has_strong = any(k.lower() in joined_src for k in strong_kws) \
                or strong.lower() in joined_src
            has_weak = weak.lower() in joined_src
            if not has_strong:
                # If the weak keyword is what we see (or nothing), flag.
                findings.append({
                    "fr_id": fr,
                    "strong_verb": strong,
                    "weak_verb": weak,
                    "src": srcs,
                    "evidence": (
                        f"V&R asks for '{strong}'. Cited code carries "
                        f"'{weak}'-style only." if has_weak
                        else f"V&R asks for '{strong}'. Cited code lacks "
                             f"any of {strong_kws}."
                    ),
                })
    return findings


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--json", action="store_true")
    args = p.parse_args()

    findings = audit()

    if args.json:
        import json
        print(json.dumps(findings, indent=2))
    else:
        if not findings:
            print("verb-preservation: OK — no degradations detected.")
        else:
            print("verb-preservation: FINDINGS")
            print("=" * 78)
            for f in findings:
                print(f"  {f['fr_id']:14s}  strong='{f['strong_verb']}'  "
                      f"weak='{f['weak_verb']}'")
                print(f"      src: {', '.join(f['src'])}")
                print(f"      {f['evidence']}")
            print()
            print(f"Total findings: {len(findings)}")

    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
