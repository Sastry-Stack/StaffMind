#!/usr/bin/env python3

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


ENTITY_SERVICE_MAP: dict[str, str] = {
    "accounts":               "src/services/account_service.py",
    "contacts":               "src/services/contact_service.py",
    "leads":                  "src/services/lead_service.py",
    "opportunities":          "src/services/opportunity_service.py",
    "opportunity_partners":   "src/services/opportunity_service.py",
    "opportunity_goal_tags":  "src/services/opportunity_service.py",
    "bulk_import_rows":       "src/services/bulk_import_service.py",
    "today_dismissals":       "src/services/today_service.py",
    "org_integration_configs": "src/services/integration_config_service.py",
    "goals_aspirations":      "src/services/goal_service.py",
    "gtm_targets":            "src/services/target_forecast_service.py",
    "bob_snapshots":          "src/services/target_forecast_service.py",
    "sales_forecasts":        "src/services/target_forecast_service.py",
    "down_size_events":       "src/services/opportunity_service.py",
    "activities":             "src/services/activity_service.py",
    "action_items":           "src/services/activity_service.py",
    "agent_decisions":        "src/services/agent_decision_service.py",
    "research_subjects":      "src/services/research_service.py",
    "research_runs":          "src/services/research_service.py",
    "research_facts":         "src/services/research_service.py",
    "research_items":         "src/services/research_service.py",
    "research_competitors":   "src/services/research_service.py",
    "research_views":         "src/services/research_service.py",
    "research_costs":         "src/services/research_ledger_service.py",
}

SCOPE_EXEMPT_TABLES: dict[str, str] = {
    "users":                  "auth + RBAC layer; reads are admin-only via auth_service",
    "service_offerings":      "org-wide catalog; no region scoping",
    "sister_companies":       "admin-only via Settings",
    "restricted_partners":    "admin-only via Settings (read internally by base.py for overlay)",
    "notifications":          "system-only via NotificationService (recipient is the actor)",
    "teams_channels":         "system-only via Teams integration",
    "integration_health":     "admin-only via Settings",
    "audit_logs":             "admin-only via /audit-trail",
    "sow_references":         "surfaced via OpportunityService when implemented",
    "claim_status_surface":   "Claim integration",
    "meeting_transcripts":    "system-write; scope at tag-approve time",
    "transcript_tags":        "system-write; scope at tag-approve time",
}


SCOPE_EXEMPT_MARKER_FILES: dict[str, str | None] = {
    "meeting_transcripts":   "src/services/transcript_service.py",
    "transcript_tags":       "src/services/transcript_tag_service.py",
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
    findings: list[str] = []
    tables = _enumerate_tenant_tables()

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
    findings: list[str] = []

    template = REPO_ROOT / ".env.staging.template"
    if template.exists():
        tpl_text = template.read_text(encoding="utf-8")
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
            continue
        src = f.read_text(encoding="utf-8")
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
    findings: list[str] = []
    excluded_paths = ("tests/", "alembic/versions/")
    bad_patterns = [
        (r'(password|passwd|api[_-]?key|secret|client[_-]?secret)\s*=\s*["\'](?!\${|[a-z]+_change_me|test_|ci_|dev_|<|x{3,}|y{3,}|0{4,}|placeholder|example|REDACTED)[A-Za-z0-9_\-+/=]{16,}["\']', "long literal secret"),
        (r'(?<![A-Z])AKIA[0-9A-Z]{16}(?![A-Z])', "AWS access key id"),
        (r'eyJ[A-Za-z0-9_\-]{20,}\.[A-Za-z0-9_\-]{20,}\.[A-Za-z0-9_\-]{20,}', "JWT literal"),
    ]
    for f in SRC_ROOT.rglob("*.py"):
        rel = f.relative_to(REPO_ROOT)
        if any(str(rel).startswith(p) for p in excluded_paths):
            continue
        src = f.read_text(encoding="utf-8")
        for pat, label in bad_patterns:
            for m in re.finditer(pat, src, re.IGNORECASE):
                if 'Field(default="' in src[max(0, m.start() - 30):m.start() + 80]:
                    continue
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
        findings=findings[:10],
    )


def check_canonical_keys_no_name_joins() -> CheckResult:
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
    findings: list[str] = []
    agents_dir = SRC_ROOT / "agents"
    if not agents_dir.exists():
        return CheckResult(
            name="p2_agent_acceptance",
            rule="every agent declares agent_id + version",
            passed=True,
            details="src/agents/ not present (skipped)",
        )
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
        rule="agent class contract (AgentBase + id + version)",
        passed=not findings,
        details=f"checked {checked} concrete agents",
        findings=findings,
    )


def check_p3_agent_registry_consistent() -> CheckResult:
    findings: list[str] = []
    agents_dir = SRC_ROOT / "agents"
    if not agents_dir.exists():
        return CheckResult(
            name="p3_agent_registry",
            rule="agent registry consistency",
            passed=True,
            details="src/agents/ not present (skipped)",
        )

    reg_text = (agents_dir / "registry.py").read_text(encoding="utf-8")
    registry_ids = set(re.findall(r'"(AGT-[A-Z0-9]+)":\s*AgentSpec', reg_text))
    if not registry_ids:
        findings.append(
            "src/agents/registry.py contains no AGT-* entries — registry "
            "load broken."
        )

    concrete_ids: dict[str, str] = {}
    for f in agents_dir.glob("*.py"):
        if f.name in ("__init__.py", "base.py", "registry.py"):
            continue
        src = f.read_text(encoding="utf-8")
        m = re.search(r"agent_id\s*=\s*['\"]([^'\"]+)['\"]", src)
        if m:
            concrete_ids[m.group(1)] = str(f.relative_to(REPO_ROOT))

    for cid, path in concrete_ids.items():
        if cid not in registry_ids:
            findings.append(
                f"{path} declares agent_id={cid!r} but it is NOT in "
                f"src/agents/registry.py REGISTRY. Add an entry or "
                f"change the id."
            )

    chunks = re.split(r'\n    "(AGT-[A-Z0-9]+)":\s*AgentSpec\(', reg_text)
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
        rule="agent registry ↔ concrete classes are consistent",
        passed=not findings,
        details=f"registry has {len(registry_ids)} entries; "
                f"{len(concrete_ids)} concrete classes",
        findings=findings,
    )


def check_registry_surfaces_resolve() -> CheckResult:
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
    findings: list[str] = []
    svc = SRC_ROOT / "services" / "bob_snapshot_service.py"
    if not svc.exists():
        findings.append("src/services/bob_snapshot_service.py missing.")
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
    allowed = {
        str((SRC_ROOT / "services" / "bob_snapshot_service.py").resolve()),
        str((SRC_ROOT / "models" / "target_bob_forecast.py").resolve()),
    }
    for f in SRC_ROOT.rglob("*.py"):
        if str(f.resolve()) in allowed:
            continue
        text = f.read_text(encoding="utf-8")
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


def check_p4_claim_is_read_mostly() -> CheckResult:
    findings: list[str] = []
    adapter = SRC_ROOT / "integrations" / "claim.py"
    if not adapter.exists():
        findings.append("src/integrations/claim.py missing.")
        return CheckResult(
            name="p4_claim_read_mostly",
            rule="IR-2 — Claim integration is read-mostly",
            passed=False, details="adapter file missing", findings=findings,
        )
    text = adapter.read_text(encoding="utf-8")

    for tok in ("def update_", "def create_", "def write_",
                "def post_", "def put_", "def patch_", "def delete_",
                "def push_", "def sync_", "def apply_", "def upsert_"):
        if tok in text:
            findings.append(
                f"src/integrations/claim.py contains {tok!r} — IR-2 "
                f"forbids any write-style function name in the Claim "
                f"adapter. Use `fetch_*` only."
            )

    for pat in (r"\.post\s*\(", r"\.put\s*\(",
                r"\.patch\s*\(", r"\.delete\s*\("):
        if re.search(pat, text):
            findings.append(
                f"src/integrations/claim.py uses HTTP write call matching "
                f"{pat!r}. IR-2: StaffMind never writes content to Claim. "
                f"Only GET (`.get(`) is allowed."
            )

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
    findings: list[str] = []
    agents_dir = SRC_ROOT / "agents"
    if not agents_dir.exists():
        return CheckResult(
            name="p3_agents_no_raw_select",
            rule="agents must not raw-SELECT entity models",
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
        rule="agents/ files must not raw-SELECT entity models",
        passed=not findings,
        details=f"scanned {sum(1 for _ in agents_dir.glob('*.py'))} agent files",
        findings=findings,
    )


def check_p3_agent_builder_router_present() -> CheckResult:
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
        rule="AgentBuilder cockpit endpoints present",
        passed=not findings,
        details="scanned src/routers/agents.py for /cockpit/* routes",
        findings=findings,
    )


def check_p2_webhook_signature_verification() -> CheckResult:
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
        rule="every webhook router verifies its shared secret",
        passed=not findings,
        details="scanned src/routers/{*webhook*,*inbound*}.py",
        findings=findings,
    )


def check_ir6_teams_first_capture() -> CheckResult:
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
        details="will extend this to require a Teams bot manifest.",
        findings=findings,
    )


def check_progress_complete_has_closure_doc() -> CheckResult:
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
    phase_re = r"Phase\s+(\d+(?:\.\d+)?[a-z]?)"
    patterns = [
        phase_re + r"\s+[—-]\s+([^\n]+?)\s+[—-]\s+\*?\*?[`'\"]?([Cc]omplete|COMPLETE)",
        phase_re + r"\s+[—-]\s+DONE\b",
        phase_re + r"[^\n]*?[Cc]omplete\b",
    ]
    claimed_phases = set()
    for pat in patterns:
        for m in re.finditer(pat, text):
            claimed_phases.add(m.group(1))
    for phase in sorted(claimed_phases):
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


CHECKS = [
    check_compile,
    check_audit_tenancy,
    check_pytest,
    check_enumeration_ir4,
    check_enumeration_integrations,
    check_no_dev_mock_default_in_prod,
    check_progress_complete_has_closure_doc,
    check_ir1_vision_allow_list,
    check_ir6_teams_first_capture,
    check_ir7_mobile_responsive,
    check_no_raw_secrets,
    check_canonical_keys_no_name_joins,
    check_p2_agent_acceptance_gates,
    check_p2_webhook_signature_verification,
    check_p3_agent_registry_consistent,
    check_registry_surfaces_resolve,
    check_p3_agent_builder_router_present,
    check_p3_agents_no_raw_select,
    check_p4_bob_write_restricted,
    check_p4_claim_is_read_mostly,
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
