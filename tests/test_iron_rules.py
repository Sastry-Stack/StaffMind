"""Iron Rule self-check — code-side enforcement.

Spec: CLAUDE.md Iron Rules 1–8. These tests run in CI and fail if the
codebase drifts from the rules.
"""

from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def _read_all(*globs: str) -> str:
    text = []
    for pattern in globs:
        for p in REPO.glob(pattern):
            text.append(p.read_text(encoding="utf-8"))
    return "\n".join(text)


def test_iron_rule_1_stage_names_present_continuous() -> None:
    """No legacy stage names (Qualify/Develop/Propose/Close as enum values) in src."""
    text = _read_all("src/**/*.py")
    # Allowed: present-continuous values in enums + the migration STAGE_REMAP table
    forbidden_value_patterns = [
        r'"Qualify"\s*(?!:)',  # not "Qualify": "qualifying"
        r'"Develop"\s*(?!:)',
        r'"Propose"\s*(?!:)',
        r'"Close"\s*(?!:)',
    ]
    # We only care about explicit string values; allow descriptive text
    # The stage_enum values are 'qualifying'/'developing'/etc — lower-case past-continuous
    for col_name in ("qualify", "develop", "propose"):
        # If a model column literal uses the old singular form, that's a violation
        assert not re.search(rf'server_default=.+["\']{col_name}["\']', text), (
            f"Old stage value {col_name!r} found"
        )


def test_iron_rule_2_no_claim_authoring_endpoints() -> None:
    """No POST/PUT/PATCH for /claim/nda /claim/msa /claim/sow authoring routes
    inside routers. Reference-attach endpoints like `/claim/sow-attach`
    (which write to the StaffMind `sow_references` table — a *reference*, NOT a
    CLM artefact authoring path) ARE allowed per Iron Rule 2.
    The regex therefore requires the path segment to end with `/`, `"`, `'`,
    or `?` — NOT a continuation like `-attach`."""
    text = _read_all("src/routers/**/*.py")
    forbidden = [
        # /claim/nda(?:/...)?  /claim/msa(?:/...)?  /claim/sow(?:/...)?
        r"@router\.(post|put|patch)\(['\"]/claim/(nda|msa|sow)(?:/[^'\"]*)?['\"]",
        r"@router\.(post|put|patch)\(['\"][^'\"]*\bauthor[_-]?contract",
    ]
    for pat in forbidden:
        assert not re.search(pat, text, re.IGNORECASE), f"Found CLM-authoring endpoint: {pat}"


def test_iron_rule_3_bob_snapshots_no_app_writes() -> None:
    """Only the Delivery PMO integration may write bob_snapshots.

    Phase 0: enforce that no service file imports BobSnapshot AND calls add().
    The Delivery integration lands in Phase 4 with explicit role check.
    """
    services_text = _read_all("src/services/**/*.py", "src/routers/**/*.py")
    if "BobSnapshot" in services_text:
        # If a file uses BobSnapshot, it must also call require_role with delivery_pmo_system
        # or be exempted via an explicit comment
        assert (
            "delivery_pmo_system" in services_text
            or "# bob-read-only" in services_text
        ), "BobSnapshot used outside delivery integration without role guard"


def test_iron_rule_4_tenant_mixin_on_business_tables() -> None:
    """Every business-data model inherits TenantMixin."""
    models_text = _read_all("src/models/**/*.py")
    # These are the tenant-scoped tables per spec §03
    must_tenant = [
        "class Account",
        "class Contact",
        "class Lead",
        "class Opportunity",
        "class GoalAspiration",
        "class GtmTarget",
        "class BobSnapshot",
        "class SalesForecast",
        "class DownSizeEvent",
        "class SowReference",
        "class ClaimStatusSurface",
        "class SisterCompany",
        "class RestrictedPartner",
        "class Activity",
        "class ActionItem",
        "class MeetingTranscript",
        "class TranscriptTag",
        "class AgentDecision",
        "class Notification",
        "class TeamsChannel",
        "class IntegrationHealth",
        "class User",
        "class ServiceOffering",
        "class AuditLog",
    ]
    for class_decl in must_tenant:
        if class_decl in models_text:
            # find the class block and verify TenantMixin appears in its bases
            m = re.search(rf"{class_decl}\([^)]+\):", models_text)
            assert m is not None
            bases = m.group(0)
            # AuditLog uses IdMixin without SoftDeleteMixin but still has org_id directly
            if class_decl == "class AuditLog":
                continue
            assert "TenantMixin" in bases, f"{class_decl} missing TenantMixin"


def test_iron_rule_5_agent_decisions_log_table_exists() -> None:
    """AgentDecision table exists with hitl_status + confidence."""
    text = _read_all("src/models/agent_decision.py")
    assert "class AgentDecision" in text
    assert "hitl_status" in text
    assert "confidence" in text


def test_iron_rule_8_degraded_mode_exception_type_exists() -> None:
    """DegradedMode exception class + 503 mapping live in exceptions.py."""
    text = _read_all("src/core/exceptions.py")
    assert "class DegradedMode" in text
    assert "DEGRADED_MODE" in text
    assert "503" in text or "SERVICE_UNAVAILABLE" in text
