#!/usr/bin/env python3
"""enforce_guardrails.py — One-command gate for CLAUDE.md.

Spec: ../staffmind-spec/CLAUDE.md sections "Implementation Expectations",
      "Enforcement Mechanisms", "Enumeration Discipline".

This script is the single thing CI calls to assert the project is in a
shippable state. Each guardrail clause in CLAUDE.md is mapped to a check
below. If any check fails, the script exits non-zero with the failing
rule listed and a pointer to the spec section.

Crucially: this script also performs the **enumeration discipline** —
it walks `TENANT_TABLES` and confirms that every entity actually has a
service path that uses the scope helpers, OR an explicit
`# SCOPE-EXEMPT:` marker. This is the gate that would have caught
RA-1..RA-5 (the re-audit findings) before they shipped.

Usage:
    python3 scripts/enforce_guardrails.py           # all checks
    python3 scripts/enforce_guardrails.py --json    # machine-readable

Exit codes:
    0   all green
    1   at least one mechanical gate failed
    2   the script itself could not run (missing files)
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_ROOT = REPO_ROOT / "src"
SCRIPTS_ROOT = REPO_ROOT / "scripts"


@dataclass
class CheckResult:
    name: str
    rule: str
    passed: bool
    details: str = ""
    findings: list[str] = field(default_factory=list)


def _run(cmd: list[str]) -> tuple[int, str]:
    """Run a subprocess and capture combined output."""
    try:
        out = subprocess.run(
            cmd,
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=120,
        )
        return out.returncode, (out.stdout + out.stderr).strip()
    except Exception as exc:  # noqa: BLE001
        return 99, str(exc)


# --- Individual gates --------------------------------------------------------

def check_compile() -> CheckResult:
    code, output = _run(
        ["python3", "-m", "compileall", "-q", "src", "tests", "scripts", "alembic"]
    )
    return CheckResult(
        name="compile",
        rule="Implementation Expectations — fully completed",
        passed=(code == 0),
        details="python3 -m compileall on src/tests/scripts/alembic",
        findings=[] if code == 0 else [output[:500]],
    )


def check_audit_tenancy() -> CheckResult:
    code, output = _run(["python3", "scripts/audit_tenancy.py"])
    return CheckResult(
        name="audit_tenancy",
        rule="IR-4 Multi-tenancy + region/RP scope (pass-1 org_id + pass-2 scope helpers)",
        passed=(code == 0),
        details=output[:300],
        findings=[] if code == 0 else [output[:500]],
    )


def check_pytest() -> CheckResult:
    import sys as _sys

    # Pre-flight: confirm pytest is actually importable. If not, fail with
    # an actionable message instead of the raw "No module named pytest"
    # stack trace that confuses reviewers.
    probe_code, probe_out = _run(
        ["python3", "-c", "import pytest, sys; print(pytest.__version__)"]
    )
    if probe_code != 0:
        return CheckResult(
            name="pytest",
            rule="Implementation Expectations — thoroughly verified",
            passed=False,
            details="pytest is not installed in this Python environment.",
            findings=[
                f"Python in use: {_sys.executable}",
                "Fix one of these ways:",
                "  (a) cd <repo-root> && pip install -e '.[dev]'  (proper)",
                "  (b) pip install pytest pytest-asyncio          (minimal)",
                "  (c) `deactivate` if you're inside a venv from another project, then re-run `make enforce`.",
            ],
        )

    code, output = _run(["python3", "-m", "pytest", "-q", "--no-header"])
    last = output.strip().splitlines()[-1] if output else ""
    return CheckResult(
        name="pytest",
        rule="Implementation Expectations — thoroughly verified",
        passed=(code == 0),
        details=last,
        findings=[] if code == 0 else [output[-800:]],
    )


def _enumerate_tenant_tables() -> set[str]:
    """The tenant tables, DERIVED from the model registry.

    This used to regex a hand-maintained ``TENANT_TABLES = {...}`` literal out
    of ``audit_tenancy.py``. Two things were wrong with that. The literal had
    drifted badly — it listed one table with no ``org_id`` column and omitted
    30 that had one — and, worse, this function **returned an empty set when
    the regex missed**, so the enumeration-discipline check downstream would
    have passed vacuously while appearing to run. A guardrail that silently
    checks nothing is more dangerous than one that is switched off, because
    the green tick is a lie.

    It now reads the registry, which cannot drift, and raises rather than
    returning empty.
    """
    import sys as _sys

    repo = SCRIPTS_ROOT.parent
    if str(repo) not in _sys.path:
        _sys.path.insert(0, str(repo))
    import src.models  # noqa: F401  (populates the registry)
    from src.db.base import Base

    tables = {name for name, t in Base.metadata.tables.items() if "org_id" in t.c}
    if not tables:
        raise RuntimeError(
            "enforce_guardrails: derived zero tenant tables from the model "
            "registry. Refusing to continue — an empty set would make the "
            "enumeration check pass without checking anything."
        )
    return tables


# The canonical entity → service-file map. Closure of IR-4 enumeration.
# Each entry says: "this tenant table is read via this service file, which
# MUST contain at least one scope-helper marker." Tables NOT in this map
# are expected to be system-only or admin-only and must be documented.
ENTITY_SERVICE_MAP: dict[str, str] = {
    "accounts":               "src/services/account_service.py",
    "contacts":               "src/services/contact_service.py",
    "leads":                  "src/services/lead_service.py",
    "opportunities":          "src/services/opportunity_service.py",
    "opportunity_partners":   "src/services/opportunity_service.py",
    "opportunity_goal_tags":  "src/services/opportunity_service.py",
    # Gained a tenant key in Phase 12 (0087-0090), which is why it appears
    # here now: the map is keyed off tables the registry reports as
    # tenant-scoped, and this one was invisible to it before.
    "bulk_import_rows":       "src/services/bulk_import_service.py",
    # Both of these were tenant tables with no entry here, and this gate did
    # not catch it because it runs from .github/workflows/ci.yml — which is
    # not the pipeline that executes. Same defect Phase 2 found in
    # audit_tenancy.py; it is now wired into azure-pipelines.yml too.
    "today_dismissals":       "src/services/today_service.py",
    "org_integration_configs": "src/services/integration_config_service.py",
    "goals_aspirations":      "src/services/goal_service.py",
    "gtm_targets":            "src/services/target_forecast_service.py",
    "bob_snapshots":          "src/services/target_forecast_service.py",
    "sales_forecasts":        "src/services/target_forecast_service.py",
    "down_size_events":       "src/services/opportunity_service.py",
    "activities":             "src/services/activity_service.py",
    "action_items":           "src/services/activity_service.py",
    # Phase 2 — agent decision service IS scope-aware
    "agent_decisions":        "src/services/agent_decision_service.py",
    # Company research (0096): every subject read is gated by the record it
    # belongs to through that record's own scoped service (`_gate_subject`),
    # and the account matching uses apply_region_scope directly.
    "research_subjects":      "src/services/research_service.py",
    "research_runs":          "src/services/research_service.py",
    "research_facts":         "src/services/research_service.py",
    "research_items":         "src/services/research_service.py",
    "research_competitors":   "src/services/research_service.py",
    "research_views":         "src/services/research_service.py",
    # Money is an org-wide, leadership-only aggregate; a spend row is named only
    # when the actor can open its subject (SCOPE-EXEMPT marker in the file).
    "research_costs":         "src/services/research_ledger_service.py",
}

# Tables that are intentionally NOT region/RP-scoped (system-only,
# admin-only, or read by a single integration). MUST appear in a
# `# SCOPE-EXEMPT: <reason>` marker on the file or be unreachable from
# region-scoped roles. Reviewer-owned list — adding here requires a
# closure document explaining why.
SCOPE_EXEMPT_TABLES: dict[str, str] = {
    "users":                  "auth + RBAC layer; reads are admin-only via auth_service",
    "service_offerings":      "org-wide catalog; no region scoping",
    "sister_companies":       "admin-only via Settings",
    "restricted_partners":    "admin-only via Settings (read internally by base.py for overlay)",
    "notifications":          "system-only via NotificationService (recipient is the actor)",
    "teams_channels":         "system-only via Teams integration",
    "integration_health":     "admin-only via Settings",
    "audit_logs":             "admin-only via /audit-trail (Phase 1.5 UI)",
    "sow_references":         "Phase 1 surfaced via OpportunityService when implemented",
    "claim_status_surface":   "Phase 4 — Claim integration",
    # Phase 2b — system-only writes via Celery worker; user-visible scope
    # is enforced at TranscriptTagService.approve time via the SCOPED
    # service .get() on the target entity. See module docstrings for the
    # `# SCOPE-EXEMPT:` rationale.
    "meeting_transcripts":    "Phase 2b — system-write; scope at tag-approve time",
    "transcript_tags":        "Phase 2b — system-write; scope at tag-approve time",
}


#: Tables whose SCOPE_EXEMPT rationale must be matched by a `# SCOPE-EXEMPT:`
# marker in the named service/model file. Each entry: tenant table →
# absolute-or-relative file path that must carry the marker. Tables with
# value `None` are exempt from the marker check (no single owning file).
SCOPE_EXEMPT_MARKER_FILES: dict[str, str | None] = {
    "meeting_transcripts":   "src/services/transcript_service.py",
    "transcript_tags":       "src/services/transcript_tag_service.py",
    # The remaining exempt tables are admin/system-only with no single
    # owning service file — no marker required.
    "users":                 None,
    "service_offerings":     None,
    "sister_companies":      None,
    "restricted_partners":   None,
    "notifications":         None,
    "teams_channels":        None,
    "integration_health":    None,
    "audit_logs":            None,
    "sow_references":        None,
    "claim_status_surface":  None,
}


def check_enumeration_ir4() -> CheckResult:
    """Enumeration discipline for IR-4 (the gate that catches RA-1..RA-5).

    RA3-OBS closure: also enforce that every SCOPE_EXEMPT table whose
    rationale is "via service X" has the `# SCOPE-EXEMPT:` marker in
    that file. Catches the case where someone moves a table into
    SCOPE_EXEMPT_TABLES but forgets the comment that explains why.
    """
    findings: list[str] = []
    tables = _enumerate_tenant_tables()

    # RA3-OBS: SCOPE_EXEMPT marker enforcement.
    for tbl, path in SCOPE_EXEMPT_MARKER_FILES.items():
        if path is None or tbl not in SCOPE_EXEMPT_TABLES:
            continue
        full = REPO_ROOT / path
        if not full.exists():
            findings.append(
                f"SCOPE_EXEMPT_MARKER_FILES claims {tbl!r} maps to {path}, "
                f"but the file does not exist."
            )
            continue
        if "# SCOPE-EXEMPT" not in full.read_text(encoding="utf-8"):
            findings.append(
                f"{path} is the documented home of SCOPE_EXEMPT table "
                f"{tbl!r} but does not carry the `# SCOPE-EXEMPT:` marker. "
                f"Add one so reviewers see the rationale in context."
            )

    # Every tenant table must be either in ENTITY_SERVICE_MAP with a
    # scope-helper-bearing service, OR in SCOPE_EXEMPT_TABLES.
    for tbl in tables:
        if tbl in SCOPE_EXEMPT_TABLES:
            continue
        service_path = ENTITY_SERVICE_MAP.get(tbl)
        if service_path is None:
            findings.append(
                f"tenant table {tbl!r} has no entry in ENTITY_SERVICE_MAP and "
                f"is not in SCOPE_EXEMPT_TABLES — add one or the other."
            )
            continue
        svc = (REPO_ROOT / service_path).read_text(encoding="utf-8")
        markers = (
            "apply_region_scope",
            "apply_restricted_partner_scope",
            "is_region_scoped",
            "get_allowed_account_ids",
            "is_restricted_partner",
            "# SCOPE-EXEMPT",
        )
        if not any(m in svc for m in markers):
            findings.append(
                f"{service_path} reads {tbl!r} but does NOT use a scope helper. "
                f"Add apply_region_scope / apply_restricted_partner_scope or "
                f"document why with # SCOPE-EXEMPT: <reason>."
            )

    return CheckResult(
        name="enumeration_ir4",
        rule="IR-4 + Enumeration Discipline (every tenant table maps to a scope-aware service)",
        passed=not findings,
        details=f"{len(tables)} tenant tables, "
                f"{len(ENTITY_SERVICE_MAP)} mapped, "
                f"{len(SCOPE_EXEMPT_TABLES)} exempt",
        findings=findings,
    )


def check_enumeration_integrations() -> CheckResult:
    """Every integration in src/integrations/ must raise DegradedMode."""
    findings: list[str] = []
    integ_dir = SRC_ROOT / "integrations"
    if not integ_dir.exists():
        return CheckResult(
            name="enumeration_integrations",
            rule="IR-8 Degraded mode + Enumeration Discipline",
            passed=False,
            details="src/integrations/ missing",
            findings=["src/integrations/ does not exist"],
        )
    for f in integ_dir.glob("*.py"):
        if f.name in ("__init__.py", "circuit_breaker.py"):
            continue
        src = f.read_text(encoding="utf-8")
        if "DegradedMode" not in src and "# SCOPE-EXEMPT" not in src:
            findings.append(
                f"src/integrations/{f.name} has no DegradedMode raise. "
                f"Iron Rule 8 requires every integration to have a documented "
                f"degraded-mode path."
            )
    return CheckResult(
        name="enumeration_integrations",
        rule="IR-8 + Enumeration Discipline",
        passed=not findings,
        details=f"checked {sum(1 for _ in integ_dir.glob('*.py'))} integration files",
        findings=findings,
    )


def check_no_dev_mock_default_in_prod() -> CheckResult:
    """Independent reviewer RA2-B1 closure:

    The previous version of this check globbed .env.staging* / .env.prod*
    files and looked for `*_DEV_MOCK=True`. With no such files in the
    repo, the check was vacuous — staging could deploy with every mock
    still active.

    The strengthened version requires:
      1. `.env.staging.template`, when present, documents the contract.
      2. Every `*_DEV_MOCK` env var defined in `src/core/config.py` MUST
         appear in the template, set to False explicitly.
      3. ANY `.env.staging*` / `.env.prod*` file (whether checked in or
         present locally) must NOT carry a `*_DEV_MOCK=True` line.
    """
    findings: list[str] = []

    # 1. The template was removed from the repo (2026-12 rebrand: only the
    #    local .env.example is kept). When one is present it is still held to
    #    the contract below; concrete env files are always checked (step 3).
    template = REPO_ROOT / ".env.staging.template"
    if template.exists():
        tpl_text = template.read_text(encoding="utf-8")
        # 2. Find every *_DEV_MOCK setting in config.py and require it
        #    appears in the template, set to False.
        cfg_text = (SRC_ROOT / "core" / "config.py").read_text(encoding="utf-8")
        mocks = set(re.findall(r"\b([A-Z_]+_DEV_MOCK)\b", cfg_text))
        for var in sorted(mocks):
            if var not in tpl_text:
                findings.append(
                    f".env.staging.template does not mention {var}. "
                    f"Every DEV_MOCK var in config.py must be explicitly "
                    f"set in the staging template."
                )
                continue
            if not re.search(rf"^{var}\s*=\s*[Ff]alse\s*$", tpl_text, re.MULTILINE):
                findings.append(
                    f".env.staging.template sets {var} to something "
                    f"other than False. Staging must explicitly disable mocks."
                )

    # 3. Concrete env files must never set True.
    for env_file in list(REPO_ROOT.glob(".env.staging*")) + list(
        REPO_ROOT.glob(".env.prod*")
    ):
        if env_file.name == ".env.staging.template":
            continue
        text = env_file.read_text(encoding="utf-8")
        if re.search(r"^[A-Z_]+_DEV_MOCK\s*=\s*[Tt]rue\s*$", text, re.MULTILINE):
            findings.append(
                f"{env_file.name} sets a *_DEV_MOCK=True — forbidden in staging/prod."
            )

    return CheckResult(
        name="no_dev_mock_in_prod",
        rule="Implementation Expectations — No mock or placeholder logic",
        passed=not findings,
        details="no staging/prod env file may set *_DEV_MOCK=True",
        findings=findings,
    )


def check_ir1_vision_allow_list() -> CheckResult:
    """IR-1: every entity / endpoint / agent must trace to a spec ID in
    docs/. We don't run a full vision walk here (too expensive) but we
    DO require that every model file declare a spec anchor in its
    module docstring (`Spec: §...` or `Spec: docs/...`). This catches
    "while we're at it" entities sneaking in."""
    findings: list[str] = []
    for f in (SRC_ROOT / "models").glob("*.py"):
        if f.name == "__init__.py":
            continue
        src = f.read_text(encoding="utf-8")
        first_lines = "\n".join(src.splitlines()[:5])
        if "Spec:" not in first_lines and "spec:" not in first_lines.lower():
            findings.append(
                f"src/models/{f.name} module docstring has no Spec: anchor."
            )
    return CheckResult(
        name="ir1_vision_anchor",
        rule="IR-1 Vision allow-list (every model declares a spec anchor)",
        passed=not findings,
        details=f"checked {sum(1 for _ in (SRC_ROOT / 'models').glob('*.py')) - 1} model files",
        findings=findings,
    )


def check_ir7_mobile_responsive() -> CheckResult:
    """IR-7: every shipped FE page must include at least one Tailwind
    responsive class (md: / lg: / sm:). This is a heuristic — a page
    can still be mobile-broken — but it catches the dead-obvious case
    of someone writing a desktop-only page."""
    frontend_pages = REPO_ROOT / "frontend" / "src" / "pages"
    if not frontend_pages.exists():
        return CheckResult(
            name="ir7_mobile_responsive",
            rule="IR-7 Mobile-responsive",
            passed=True,
            details="frontend/src/pages not present (skipped)",
        )
    findings: list[str] = []
    for f in frontend_pages.glob("*.tsx"):
        if f.name in ("Placeholder.tsx", "Landing.tsx", "Login.tsx"):
            continue  # gated separately
        src = f.read_text(encoding="utf-8")
        # Tailwind responsive prefixes
        has_responsive = any(
            f' {p}:' in src or f'"{p}:' in src or f"'{p}:" in src
            for p in ("sm", "md", "lg", "xl", "2xl")
        )
        if not has_responsive:
            findings.append(
                f"frontend/src/pages/{f.name} has no Tailwind responsive class "
                f"(sm:/md:/lg:/xl:/2xl:); page likely mobile-broken."
            )
    return CheckResult(
        name="ir7_mobile_responsive",
        rule="IR-7 Mobile-responsive (every page has responsive Tailwind)",
        passed=not findings,
        details=f"scanned {sum(1 for _ in frontend_pages.glob('*.tsx'))} pages",
        findings=findings,
    )


def check_no_raw_secrets() -> CheckResult:
    """Implementation Expectations: no raw secrets / passwords / api keys
    hardcoded in source. Heuristic regex — checks for obviously-literal
    values. False positives encouraged: rather have an annoying false
    flag than miss a real credential."""
    findings: list[str] = []
    # Files to exclude from the scan (tests legitimately use synthetic secrets)
    excluded_paths = ("tests/", "alembic/versions/")
    bad_patterns = [
        # password / secret / api_key followed by a long literal string
        (r'(password|passwd|api[_-]?key|secret|client[_-]?secret)\s*=\s*["\'](?!\${|[a-z]+_change_me|test_|ci_|dev_|<|x{3,}|y{3,}|0{4,}|placeholder|example|REDACTED)[A-Za-z0-9_\-+/=]{16,}["\']', "long literal secret"),
        # AWS key ID pattern
        (r'(?<![A-Z])AKIA[0-9A-Z]{16}(?![A-Z])', "AWS access key id"),
        # JWT token
        (r'eyJ[A-Za-z0-9_\-]{20,}\.[A-Za-z0-9_\-]{20,}\.[A-Za-z0-9_\-]{20,}', "JWT literal"),
    ]
    for f in SRC_ROOT.rglob("*.py"):
        rel = f.relative_to(REPO_ROOT)
        if any(str(rel).startswith(p) for p in excluded_paths):
            continue
        src = f.read_text(encoding="utf-8")
        for pat, label in bad_patterns:
            for m in re.finditer(pat, src, re.IGNORECASE):
                # Skip our own settings field declarations (they're pydantic Field defaults of "")
                if 'Field(default="' in src[max(0, m.start() - 30):m.start() + 80]:
                    continue
                # Skip src/core/config.py — that's where env names live
                if f.name == "config.py":
                    continue
                findings.append(
                    f"{rel}:{src[:m.start()].count(chr(10))+1} possible {label}: {m.group(0)[:60]}…"
                )
    return CheckResult(
        name="no_raw_secrets",
        rule="Implementation Expectations: no raw secrets in source",
        passed=not findings,
        details=f"scanned {sum(1 for _ in SRC_ROOT.rglob('*.py'))} python files",
        findings=findings[:10],  # cap output
    )


def check_canonical_keys_no_name_joins() -> CheckResult:
    """Production-Hardening Clause 4: cross-table joins must use canonical
    UUID keys, not display names. Heuristic — look for joins of the
    form `OtherModel.name == something` in service files."""
    findings: list[str] = []
    suspect_pattern = re.compile(
        r"\.join\([^)]*?\b\w+\.name\s*==", re.MULTILINE
    )
    for f in (SRC_ROOT / "services").glob("*.py"):
        src = f.read_text(encoding="utf-8")
        for m in suspect_pattern.finditer(src):
            findings.append(
                f"src/services/{f.name} appears to JOIN on `.name` "
                f"(Clause 4): {m.group(0)}"
            )
    return CheckResult(
        name="canonical_keys",
        rule="Production-Hardening Clause 4 (canonical keys, not display names)",
        passed=not findings,
        details="scanned src/services/*.py for `JOIN ... .name ==`",
        findings=findings,
    )


def check_p2_agent_acceptance_gates() -> CheckResult:
    """Phase 2 gate: every agent file in src/agents/ must declare
    `agent_id` and `version` as class attrs. Catches stub agents
    sneaking in without a Phase-2-acceptance-gate doc reference."""
    findings: list[str] = []
    agents_dir = SRC_ROOT / "agents"
    if not agents_dir.exists():
        return CheckResult(
            name="p2_agent_acceptance",
            rule="Phase 2 — every agent declares agent_id + version",
            passed=True,
            details="src/agents/ not present (skipped)",
        )
    # Phase 3: registry.py is the SSOT for agent_ids, NOT an agent class.
    NON_AGENT_FILES = ("__init__.py", "base.py", "registry.py")
    checked = 0
    for f in agents_dir.glob("*.py"):
        if f.name in NON_AGENT_FILES:
            continue
        checked += 1
        src = f.read_text(encoding="utf-8")
        if "agent_id" not in src or "version" not in src:
            findings.append(
                f"src/agents/{f.name} does not declare agent_id + version "
                "class attributes."
            )
        if "AgentBase" not in src:
            findings.append(
                f"src/agents/{f.name} does not subclass AgentBase — "
                "every agent MUST inherit the HITL + budget plumbing."
            )
    return CheckResult(
        name="p2_agent_acceptance",
        rule="Phase 2 — agent class contract (AgentBase + id + version)",
        passed=not findings,
        details=f"checked {checked} concrete agents",
        findings=findings,
    )


def check_p3_agent_registry_consistent() -> CheckResult:
    """Phase 3 gate: every concrete agent class in src/agents/ MUST
    declare an `agent_id` matching an entry in `src/agents/registry.py`
    REGISTRY, AND every registry entry whose `phase` is "live" (not 4/5)
    MUST have a concrete agent class file.

    Together these catch the two registry-drift failure modes:
      (a) someone ships an agent that the cockpit doesn't know about, or
      (b) the cockpit advertises an agent that doesn't exist.
    """
    findings: list[str] = []
    agents_dir = SRC_ROOT / "agents"
    if not agents_dir.exists():
        return CheckResult(
            name="p3_agent_registry",
            rule="Phase 3 — agent registry consistency",
            passed=True,
            details="src/agents/ not present (skipped)",
        )

    # Pull registry agent_ids by parsing the registry file (cheap, no exec).
    reg_text = (agents_dir / "registry.py").read_text(encoding="utf-8")
    registry_ids = set(re.findall(r'"(AGT-[A-Z0-9]+)":\s*AgentSpec', reg_text))
    if not registry_ids:
        findings.append(
            "src/agents/registry.py contains no AGT-* entries — registry "
            "load broken."
        )

    # Pull agent_id declarations from concrete agent files.
    concrete_ids: dict[str, str] = {}
    for f in agents_dir.glob("*.py"):
        if f.name in ("__init__.py", "base.py", "registry.py"):
            continue
        src = f.read_text(encoding="utf-8")
        m = re.search(r"agent_id\s*=\s*['\"]([^'\"]+)['\"]", src)
        if m:
            concrete_ids[m.group(1)] = str(f.relative_to(REPO_ROOT))

    # (a) every concrete agent must be in the registry
    for cid, path in concrete_ids.items():
        if cid not in registry_ids:
            findings.append(
                f"{path} declares agent_id={cid!r} but it is NOT in "
                f"src/agents/registry.py REGISTRY. Add an entry or "
                f"change the id."
            )

    # (b) every live registry entry must have EITHER a concrete file OR
    # an `embedded_in_service=` annotation in the registry.
    # Parse each AgentSpec body by splitting the registry literal on the
    # entry-key marker. This avoids the regex-paren-matching pitfall the
    # earlier version hit (Decimal("0.10"), terminated the body early).
    chunks = re.split(r'\n    "(AGT-[A-Z0-9]+)":\s*AgentSpec\(', reg_text)
    # chunks[0] is the preamble; subsequent pairs are (agent_id, body).
    for i in range(1, len(chunks), 2):
        aid = chunks[i]
        body = chunks[i + 1] if i + 1 < len(chunks) else ""
        phase_m = re.search(r'phase="([^"]+)"', body)
        if not phase_m:
            continue
        phase = phase_m.group(1)
        if phase in ("4", "5"):
            continue
        if aid in concrete_ids:
            continue
        emb_m = re.search(r'embedded_in_service="([^"]+)"', body)
        if emb_m:
            emb_path = REPO_ROOT / emb_m.group(1)
            if not emb_path.exists():
                findings.append(
                    f"Registry entry {aid} declares embedded_in_service="
                    f"{emb_m.group(1)!r}, but that file does not exist."
                )
            continue
        findings.append(
            f"Registry entry {aid} (phase={phase}) has no concrete agent "
            f"class file under src/agents/ and no embedded_in_service= "
            f"annotation. Add one or mark the entry deferred."
        )
    return CheckResult(
        name="p3_agent_registry",
        rule="Phase 3 — agent registry ↔ concrete classes are consistent",
        passed=not findings,
        details=f"registry has {len(registry_ids)} entries; "
                f"{len(concrete_ids)} concrete classes",
        findings=findings,
    )


def check_registry_surfaces_resolve() -> CheckResult:
    """CTO-REVIEW-V1 H-5 gate (Hard Rule 9, 004 §13.18): every `surfaces`
    entry in the agent registry must resolve to something REAL —

      * ``METHOD /api/v1/...``   → a route composed from an APIRouter
        prefix + decorator in src/routers/*.py
      * ``src.jobs.tasks.name``  → a task function defined in jobs/tasks.py
      * ``foo_service.method``   → a method on src/services/foo_service.py

    The previous lint only checked file↔entry existence, which let dead
    agents advertise routes and Celery tasks that never existed."""
    findings: list[str] = []
    reg_file = SRC_ROOT / "agents" / "registry.py"
    if not reg_file.exists():
        return CheckResult(
            name="registry_surfaces",
            rule="Registry surfaces resolve to real routes/tasks/services",
            passed=True,
            details="registry not present (skipped)",
        )
    reg_text = reg_file.read_text(encoding="utf-8")
    surfaces: list[str] = re.findall(r'"((?:GET|POST|PUT|PATCH|DELETE) [^"]+)"', reg_text)
    surfaces += re.findall(r'"(src\.jobs\.tasks\.[a-z_0-9]+)"', reg_text)
    surfaces += re.findall(r'"([a-z_0-9]+_service\.[a-z_0-9]+)"', reg_text)

    # Compose the set of real "<METHOD> <full_path>" routes textually.
    real_routes: set[str] = set()
    for f in (SRC_ROOT / "routers").glob("*.py"):
        text = f.read_text(encoding="utf-8")
        prefix_m = re.search(r'APIRouter\(\s*prefix="([^"]*)"', text)
        prefix = prefix_m.group(1) if prefix_m else ""
        for method, path in re.findall(
            r'@router\.(get|post|put|patch|delete)\(\s*\n?\s*"([^"]*)"', text
        ):
            real_routes.add(f"{method.upper()} {prefix}{path}")

    tasks_text = (SRC_ROOT / "jobs" / "tasks.py").read_text(encoding="utf-8")
    checked = 0
    for s in surfaces:
        checked += 1
        if s.startswith("src.jobs.tasks."):
            fn = s.rsplit(".", 1)[1]
            if f"def {fn}(" not in tasks_text:
                findings.append(
                    f"Registry surface {s!r} names a Celery task that does "
                    "not exist in src/jobs/tasks.py."
                )
        elif " " in s and s.split(" ", 1)[1].startswith("/"):
            if s not in real_routes:
                findings.append(
                    f"Registry surface {s!r} does not match any real route "
                    "(APIRouter prefix + decorator scan)."
                )
        else:
            svc_file, method = s.split(".", 1)
            svc_path = SRC_ROOT / "services" / f"{svc_file}.py"
            if not svc_path.exists() or f"def {method}(" not in svc_path.read_text(
                encoding="utf-8"
            ):
                findings.append(
                    f"Registry surface {s!r} names a service method that "
                    "does not exist."
                )
    return CheckResult(
        name="registry_surfaces",
        rule="Registry surfaces resolve to real routes/tasks/services",
        passed=not findings,
        details=f"resolved {checked} declared surfaces",
        findings=findings,
    )


def check_p4_bob_write_restricted() -> CheckResult:
    """Iron Rule 3 mechanical gate: only `delivery_pmo_system` writes to
    `bob_snapshots`.

    RA5-H2 closure: the prior version only scanned `src/services/*.py`.
    A `BobSnapshot(...)` instantiation in `routers/`, `jobs/`, or
    `agents/` would have slipped past. We now scan ALL of `src/` except
    the one file that's allowed to instantiate the model.
    """
    findings: list[str] = []
    svc = SRC_ROOT / "services" / "bob_snapshot_service.py"
    if not svc.exists():
        findings.append("src/services/bob_snapshot_service.py missing (Phase 4).")
    else:
        text = svc.read_text(encoding="utf-8")
        if "delivery_pmo_system" not in text:
            findings.append(
                "BobSnapshotService must explicitly check actor.role == "
                "'delivery_pmo_system' (Iron Rule 3)."
            )
        if "WRITER_ROLE" not in text:
            findings.append(
                "BobSnapshotService should declare an explicit WRITER_ROLE "
                "constant for review-time clarity."
            )
    # RA5-H2: scan EVERY .py file under src/ except the writer + model file.
    allowed = {
        str((SRC_ROOT / "services" / "bob_snapshot_service.py").resolve()),
        str((SRC_ROOT / "models" / "target_bob_forecast.py").resolve()),
    }
    for f in SRC_ROOT.rglob("*.py"):
        if str(f.resolve()) in allowed:
            continue
        text = f.read_text(encoding="utf-8")
        # Match the constructor form `BobSnapshot(` (not imports / type hints).
        if re.search(r"\bBobSnapshot\s*\(", text):
            findings.append(
                f"{f.relative_to(REPO_ROOT)} instantiates BobSnapshot. "
                f"Only BobSnapshotService.upsert_from_delivery may write "
                f"this row (Iron Rule 3)."
            )
    return CheckResult(
        name="p4_bob_write_restricted",
        rule="IR-3 — only delivery_pmo_system writes bob_snapshots",
        passed=not findings,
        details="scanned ALL src/**/*.py for BobSnapshot( outside the writer",
        findings=findings,
    )


def check_verb_preservation() -> CheckResult:
    """Build Upgrade 4 — verb-preservation lint.

    Run scripts/audit_verb_preservation.py to flag silent degradations
    between the V&R requirement (e.g. "auto-publish") and the cited
    src code (e.g. only calls "log"). Heuristic, expects a small number
    of false positives — the value is BLOCKING future degradations.
    """
    code, output = _run(["python3", "scripts/audit_verb_preservation.py"])
    findings: list[str] = []
    if code != 0:
        findings.append(output[-1500:])
    return CheckResult(
        name="verb_preservation",
        rule="Build Upgrade 4 — V&R verb must survive into the code path",
        passed=(code == 0),
        details="scripts/audit_verb_preservation.py exit 0",
        findings=findings,
    )


def check_phase5_fr_coverage_audit() -> CheckResult:
    """Phase 5 mechanical gate: every V&R FR-ID is Built or Deferred.

    Runs `scripts/audit_fr_coverage.py`. Exit code 0 means every FR-ID
    has both src + test evidence (the test-citation gate added in
    Phase 5) OR is documented in DEFERRED.md. A non-zero exit means
    real gaps remain — fail the build.
    """
    code, output = _run(["python3", "scripts/audit_fr_coverage.py"])
    findings: list[str] = []
    if code != 0:
        # Capture the tail so reviewers see the actual gap rows.
        findings.append(output[-1200:])
    # Phantom citations (cited paths that don't exist) are surfaced
    # even when the script returns 0 — treat as a hard failure too.
    if "PHANTOM" in output:
        findings.append(
            "audit_fr_coverage.py reported PHANTOM coverage-map citations "
            "(cited file does not exist). Fix the cited paths or remove "
            "the row in COVERAGE-MAP.md."
        )
    return CheckResult(
        name="phase5_fr_coverage_audit",
        rule="Phase 5 — every V&R FR-ID is Built (src+test) or Deferred",
        passed=(code == 0 and "PHANTOM" not in output),
        details="scripts/audit_fr_coverage.py exit 0 + no PHANTOM lines",
        findings=findings,
    )


def check_p4_claim_is_read_mostly() -> CheckResult:
    """Iron Rule 2 mechanical gate: Claim is SoT for contracts.

    RA5-H3 closure: function-name prefixes (`def post_`, `def write_`)
    were the only signal in the prior version. A function literally named
    `def fetch_and_apply` that POSTed inside would slip through. We now
    ALSO scan for HTTP-write verb calls (`.post(`, `.put(`, `.patch(`,
    `.delete(`) and explicit method literals (`"POST"`, etc.) in
    `claim.py`.
    """
    findings: list[str] = []
    adapter = SRC_ROOT / "integrations" / "claim.py"
    if not adapter.exists():
        findings.append("src/integrations/claim.py missing (Phase 4).")
        return CheckResult(
            name="p4_claim_read_mostly",
            rule="IR-2 — Claim integration is read-mostly",
            passed=False, details="adapter file missing", findings=findings,
        )
    text = adapter.read_text(encoding="utf-8")

    # 1. Forbidden function name prefixes (original check)
    for tok in ("def update_", "def create_", "def write_",
                "def post_", "def put_", "def patch_", "def delete_",
                "def push_", "def sync_", "def apply_", "def upsert_"):
        if tok in text:
            findings.append(
                f"src/integrations/claim.py contains {tok!r} — IR-2 "
                f"forbids any write-style function name in the Claim "
                f"adapter. Use `fetch_*` only."
            )

    # 2. Forbidden HTTP write verbs in client calls
    for pat in (r"\.post\s*\(", r"\.put\s*\(",
                r"\.patch\s*\(", r"\.delete\s*\("):
        if re.search(pat, text):
            findings.append(
                f"src/integrations/claim.py uses HTTP write call matching "
                f"{pat!r}. IR-2: StaffMind never writes content to Claim. "
                f"Only GET (`.get(`) is allowed."
            )

    # 3. Forbidden HTTP method literals
    for verb in ('"POST"', '"PUT"', '"PATCH"', '"DELETE"',
                 "'POST'", "'PUT'", "'PATCH'", "'DELETE'"):
        if verb in text:
            findings.append(
                f"src/integrations/claim.py references HTTP method literal "
                f"{verb}. IR-2: only GET allowed."
            )

    return CheckResult(
        name="p4_claim_read_mostly",
        rule="IR-2 — Claim integration is read-mostly (no write fn names + no write HTTP verbs)",
        passed=not findings,
        details="scanned src/integrations/claim.py for name prefixes + HTTP write verbs",
        findings=findings,
    )


def check_p3_agents_no_raw_select() -> CheckResult:
    """RA4-M2 closure: agents/ files must NOT raw-SELECT entity models.
    Every read must route through the scoped service so IR-4
    (region + restricted-partner) applies. The same lint exists for
    routers/; this extends it to agents/."""
    findings: list[str] = []
    agents_dir = SRC_ROOT / "agents"
    if not agents_dir.exists():
        return CheckResult(
            name="p3_agents_no_raw_select",
            rule="Phase 3 — agents must not raw-SELECT entity models",
            passed=True,
            details="src/agents/ not present (skipped)",
        )
    forbidden = (
        "Opportunity", "Lead", "Account", "Contact",
        "GoalAspiration", "GtmTarget", "BobSnapshot",
        "Activity", "ActionItem",
        "MeetingTranscript", "TranscriptTag",
    )
    for f in agents_dir.glob("*.py"):
        if f.name in ("__init__.py", "base.py", "registry.py"):
            continue
        src = f.read_text(encoding="utf-8")
        for model in forbidden:
            # Match `select(Model)` and `select(Model,...)` — but NOT
            # `select(Model.column)` (narrow column projections for
            # analytics are acceptable because they can't leak full rows
            # and stay org-scoped via the WHERE clause). The trailing
            # `[,\s)]` requires the token after Model to be a comma,
            # whitespace, or close-paren — NOT a `.col` access.
            pat = re.compile(rf"\bselect\(\s*{model}\s*[,\s)]")
            if pat.search(src):
                findings.append(
                    f"src/agents/{f.name} raw-SELECTs {model} directly. "
                    f"Route through the SCOPED service (e.g. "
                    f"{model.replace('Aspiration', '')}Service.get/.list) "
                    f"so IR-4 region + RP scope apply."
                )
    return CheckResult(
        name="p3_agents_no_raw_select",
        rule="Phase 3 — agents/ files must not raw-SELECT entity models",
        passed=not findings,
        details=f"scanned {sum(1 for _ in agents_dir.glob('*.py'))} agent files",
        findings=findings,
    )


def check_p3_agent_builder_router_present() -> CheckResult:
    """Phase 3 gate: AgentBuilder cockpit endpoints must exist."""
    findings: list[str] = []
    src = (SRC_ROOT / "routers" / "agents.py").read_text(encoding="utf-8")
    required = (
        "/cockpit/settings",
        "/cockpit/enable",
        "/cockpit/thresholds",
        "/cockpit/gate",
        "/cockpit/telemetry",
    )
    for path in required:
        if path not in src:
            findings.append(
                f"src/routers/agents.py is missing cockpit endpoint {path!r}."
            )
    return CheckResult(
        name="p3_agent_builder_router",
        rule="Phase 3 — AgentBuilder cockpit endpoints present",
        passed=not findings,
        details="scanned src/routers/agents.py for /cockpit/* routes",
        findings=findings,
    )


def check_p2_webhook_signature_verification() -> CheckResult:
    """Phase 2 gate: every router under src/routers/ whose name contains
    'webhook' or 'inbound' must call _verify_shared_secret or carry the
    `# WEBHOOK-EXEMPT:` marker. Caught the 'forgot the HMAC header
    handler' mistake before it shipped."""
    findings: list[str] = []
    routers_dir = SRC_ROOT / "routers"
    for f in routers_dir.glob("*.py"):
        if "webhook" not in f.name and "inbound" not in f.name:
            continue
        src = f.read_text(encoding="utf-8")
        markers = (
            "_verify_shared_secret",
            "_check_shared_secret",
            "hmac.compare_digest",
            "# WEBHOOK-EXEMPT",
        )
        if not any(m in src for m in markers):
            findings.append(
                f"src/routers/{f.name} is a webhook router but does not "
                f"verify a shared secret. Add hmac.compare_digest(...) "
                f"on the X-* header OR mark `# WEBHOOK-EXEMPT: <reason>`."
            )
    return CheckResult(
        name="p2_webhook_signing",
        rule="Phase 2 — every webhook router verifies its shared secret",
        passed=not findings,
        details="scanned src/routers/{*webhook*,*inbound*}.py",
        findings=findings,
    )


def check_ir6_teams_first_capture() -> CheckResult:
    """IR-6: the default lead/opp/note/activity capture path must include
    a Teams hook. Phase 1 implementation: a documented Teams integration
    file MUST exist for opportunity channels (already exists). The Teams
    capture bot itself lands in Phase 2a (AGT-02). This check enforces
    that the Teams adapter file remains present and contains a
    `create_opportunity_channel` symbol (the Phase-1 minimum)."""
    findings: list[str] = []
    graph_path = SRC_ROOT / "integrations" / "graph.py"
    if not graph_path.exists():
        findings.append("src/integrations/graph.py missing — IR-6 Teams-first.")
    else:
        src = graph_path.read_text(encoding="utf-8")
        if "create_opportunity_channel" not in src:
            findings.append(
                "src/integrations/graph.py is missing create_opportunity_channel"
                " — IR-6 Teams-first capture surface."
            )
        if "post_chat_message" not in src:
            findings.append(
                "src/integrations/graph.py is missing post_chat_message"
                " — IR-6 Teams chat (for notifications) and AGT-02 prep."
            )
    return CheckResult(
        name="ir6_teams_first",
        rule="IR-6 Teams-first capture (Phase-1 minimum: Graph adapter present)",
        passed=not findings,
        details="Phase 2a will extend this to require a Teams bot manifest.",
        findings=findings,
    )


def check_progress_complete_has_closure_doc() -> CheckResult:
    """Iron Rule 9: every `complete` row in PROGRESS-CODE.md must reference
    a closure doc under staffmind-spec/devils-advocate/. If a row says
    "complete" but no wave-pass doc references it, that's IR-9."""
    progress = REPO_ROOT / "PROGRESS-CODE.md"
    findings: list[str] = []
    if not progress.exists():
        return CheckResult(
            name="ir9_progress_closure",
            rule="IR-9 No premature completion",
            passed=False,
            details="PROGRESS-CODE.md missing",
            findings=["PROGRESS-CODE.md not found"],
        )
    text = progress.read_text(encoding="utf-8")
    # RA3-C1 closure (independent-reviewer Round-2 finding): the prior
    # regex only matched bare integer phases (`Phase 0`, `Phase 1`). It
    # silently NO-OP'd for `Phase 1.5`, `Phase 2a`, `Phase 2b`, etc. —
    # i.e., for every phase since Phase 1. The gate has therefore been a
    # ghost gate for 4 phases. Fix: phase number is now `\d+(?:[.]\d+)?[a-z]?`
    # so 1.5, 2a, 2b, 3 all match.
    phase_re = r"Phase\s+(\d+(?:\.\d+)?[a-z]?)"
    patterns = [
        # "Phase N — Title — **complete (...)**" or "`complete`"
        phase_re + r"\s+[—-]\s+([^\n]+?)\s+[—-]\s+\*?\*?[`'\"]?([Cc]omplete|COMPLETE)",
        # "## Phase 0 — DONE" (the only file using the bare DONE form)
        phase_re + r"\s+[—-]\s+DONE\b",
        # "Phase 2 — ... — complete (2a + 2a-followups + 2b)" — composite form
        phase_re + r"[^\n]*?[Cc]omplete\b",
    ]
    claimed_phases = set()
    for pat in patterns:
        for m in re.finditer(pat, text):
            claimed_phases.add(m.group(1))
    # Map each declared phase to the wave-pass docs that count as its closure.
    # Accept: wave-N-pass.md, wave-N-pass-vM.md, wave-N-pass-addendum.md,
    # wave-N-followups-pass.md, wave-N-pass-v2-addendum.md, recertification-*.md.
    for phase in sorted(claimed_phases):
        # Phase identifier on disk uses the same form as in PROGRESS-CODE.
        escaped = re.escape(phase)
        closure_re = (
            rf"wave-{escaped}(?:-followups)?-pass(?:-v\d+)?(?:-addendum)?\.md"
            r"|recertification-\d{4}-\d{2}-\d{2}\.md"
        )
        if not re.search(closure_re, text):
            findings.append(
                f"PROGRESS-CODE.md claims Phase {phase} complete/DONE but does "
                f"not link to a wave-{phase}-pass*.md or "
                f"recertification-*.md closure document."
            )
    return CheckResult(
        name="ir9_progress_closure",
        rule="IR-9 No premature completion",
        passed=not findings,
        details="walked PROGRESS-CODE.md phase rows",
        findings=findings,
    )


# --- Runner ------------------------------------------------------------------

CHECKS = [
    check_compile,
    check_audit_tenancy,
    check_pytest,
    check_enumeration_ir4,
    check_enumeration_integrations,
    check_no_dev_mock_default_in_prod,
    check_progress_complete_has_closure_doc,
    # P1.5 closures of previously-aspirational lints
    check_ir1_vision_allow_list,
    check_ir6_teams_first_capture,
    check_ir7_mobile_responsive,
    check_no_raw_secrets,
    check_canonical_keys_no_name_joins,
    # Phase 2 mechanical gates
    check_p2_agent_acceptance_gates,
    check_p2_webhook_signature_verification,
    # Phase 3 mechanical gates
    check_p3_agent_registry_consistent,
    check_registry_surfaces_resolve,
    check_p3_agent_builder_router_present,
    check_p3_agents_no_raw_select,  # RA4-M2
    # Phase 4 mechanical gates
    check_p4_bob_write_restricted,    # IR-3
    check_p4_claim_is_read_mostly,    # IR-2
    # Phase 5 mechanical gate — V&R FR-ID coverage audit
    check_phase5_fr_coverage_audit,
    # Build Upgrade 4 — verb-preservation lint
    check_verb_preservation,
]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="JSON output")
    args = parser.parse_args()

    results: list[CheckResult] = [c() for c in CHECKS]
    overall_pass = all(r.passed for r in results)

    if args.json:
        print(json.dumps(
            {
                "passed": overall_pass,
                "checks": [
                    {
                        "name": r.name,
                        "rule": r.rule,
                        "passed": r.passed,
                        "details": r.details,
                        "findings": r.findings,
                    }
                    for r in results
                ],
            },
            indent=2,
        ))
    else:
        print("=" * 72)
        print(" enforce_guardrails — StaffMind CLAUDE.md")
        print("=" * 72)
        for r in results:
            mark = "✅" if r.passed else "❌"
            print(f"{mark} {r.name:32s}  {r.rule}")
            if r.details:
                print(f"   {r.details}")
            for f in r.findings:
                print(f"      → {f}")
        print("=" * 72)
        if overall_pass:
            print(" ALL GATES GREEN.")
        else:
            print(" ❌ One or more gates failed. Spec §Enforcement Mechanisms.")
        print("=" * 72)

    return 0 if overall_pass else 1


if __name__ == "__main__":
    sys.exit(main())
