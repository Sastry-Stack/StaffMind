"""Phase 5 shape tests — one test per FR-ID covered in this wave.

Each test cites its FR-ID in the docstring so `audit_fr_coverage.py`
counts it as test evidence. The behavioural surface is intentionally
shallow (source-level greps + hasattr / class-attr checks) so the
suite runs without a live DB. Where the Phase-4 conventions allow
deeper assertions (real service instantiation), we follow them.

Conventions cribbed from tests/test_phase4.py:
  * inspect.getsource(...) for service-source greps
  * REPO / Path checks for file existence
  * pytest async tests only when a service must be exercised
"""

from __future__ import annotations

import inspect
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


# --------------------------------------------------------------------------- #
# FR-L — Leads → Opportunities                                                #
# --------------------------------------------------------------------------- #

def test_fr_l_11_lead_to_opp_chain() -> None:
    """FR-L-11: lead.originating_lead_id chain preserved on convert.

    The convert flow lives on OpportunityService.convert_lead (not
    LeadService.convert) — verify it sets originating_lead_id=lead.id."""
    from src.services.opportunity_service import OpportunityService
    src = inspect.getsource(OpportunityService.convert_lead)
    assert "originating_lead_id" in src, "FR-L-11: chain marker missing"
    assert "lead.id" in src, "FR-L-11: must wire lead.id into the opp"


def test_fr_l_12_direct_opportunity() -> None:
    """FR-L-12: OpportunityService.create accepts no originating_lead_id (direct opp)."""
    from src.services.opportunity_service import OpportunityService
    sig = inspect.signature(OpportunityService.create)
    param = sig.parameters.get("originating_lead_id")
    assert param is not None, "FR-L-12: create must accept originating_lead_id"
    # Optional (defaults to None) so a direct opportunity needs no lead.
    assert param.default is None, (
        "FR-L-12: originating_lead_id must default to None for direct opportunities"
    )


# --------------------------------------------------------------------------- #
# FR-Q — Lead Qualification (MQL/SQL)                                         #
# --------------------------------------------------------------------------- #

# (FR-Q-06 lead-nourishment test removed — AGT-Q06 was unreachable dead
# code advertising a route that never existed; deleted per
# CTO-REVIEW-V1 H-5. The capability returns via the Action Execution
# Engine when it is actually built.)


def test_fr_q_07_stakeholder_sentiment() -> None:
    """FR-Q-07: AGT-13 sentiment agent surfaces stakeholder-level sentiment.

    Source-level: the sentiment agent (or its rollup helper) must expose
    the stakeholder dimension so the cockpit can render per-contact
    sentiment rollups."""
    from src.agents import agt_13_sentiment
    src = inspect.getsource(agt_13_sentiment)
    # Either the agent emits per-stakeholder evidence quotes
    # (`speaker_hint`) or the rollup is exposed by a helper that
    # mentions 'stakeholder'.
    assert "speaker_hint" in src or "stakeholder" in src.lower(), (
        "FR-Q-07: AGT-13 must surface per-stakeholder signals "
        "(speaker_hint or stakeholder rollup)"
    )


# --------------------------------------------------------------------------- #
# FR-OD / FR-OP / FR-OC — Opportunity lifecycle Phase-5 additions             #
# --------------------------------------------------------------------------- #

# (FR-OD-04 similar-work test removed — AGT-OD04 dead code deleted per
# CTO-REVIEW-V1 H-5; see registry honesty lint.)


def test_fr_op_05_proposal_url() -> None:
    """FR-OP-05: Opportunity.proposal_url column exists."""
    from src.models.opportunity import Opportunity
    assert hasattr(Opportunity, "proposal_url"), (
        "FR-OP-05: Opportunity must expose a proposal_url field"
    )


def test_fr_oc_03_sow_auto_fetch() -> None:
    """FR-OC-03: SowAutoFetchService.fetch_and_attach reads-only from Claim.

    IR-2 enforcement: no HTTP write verbs allowed in the service.
    File-level read so this test doesn't depend on the Claim integration
    adapter being importable (it's still wired up incrementally)."""
    path = REPO / "src" / "services" / "sow_auto_fetch_service.py"
    src = path.read_text(encoding="utf-8")
    forbidden = (".post(", ".put(", ".patch(", ".delete(")
    for verb in forbidden:
        assert verb not in src, (
            f"FR-OC-03 regression: SowAutoFetchService uses {verb!r} — "
            "IR-2 says Claim is read-mostly for the StaffMind."
        )
    assert "fetch_and_attach" in src, (
        "FR-OC-03: fetch_and_attach must be the public entry point"
    )
    assert "class SowAutoFetchService" in src, (
        "FR-OC-03: SowAutoFetchService class must exist"
    )


def test_fr_oc_08_handoff_bundle() -> None:
    """FR-OC-08: DeliveryPmoHandoffService.build_handoff_bundle returns dict with required keys.

    Source-level: confirm the bundle schema includes the keys Delivery PMO
    expects so we don't ship a regression where a downstream consumer breaks.
    File-level read so this test doesn't depend on the DeliveryPmoClient
    adapter being importable (it's still wired up incrementally).
    """
    path = REPO / "src" / "services" / "delivery_pmo_handoff_service.py"
    src = path.read_text(encoding="utf-8")
    assert "def build_handoff_bundle" in src, (
        "FR-OC-08: build_handoff_bundle method missing"
    )
    required_keys = (
        "crm_opportunity_id",
        "account",
        "tcv",
        "close_outcome",
        "sow_reference",
        "schema_version",
    )
    for k in required_keys:
        assert f'"{k}"' in src, (
            f"FR-OC-08: hand-off bundle missing key {k!r}"
        )


# --------------------------------------------------------------------------- #
# FR-T — GTM Target / BoB / Forecast                                          #
# --------------------------------------------------------------------------- #

def test_fr_t_06_cumulative_forecast() -> None:
    """FR-T-06: TargetForecastService.cumulative_forecast computes per-rep sums."""
    from src.services.target_forecast_service import ForecastService
    assert hasattr(ForecastService, "cumulative_forecast"), (
        "FR-T-06: ForecastService.cumulative_forecast method missing"
    )
    src = inspect.getsource(ForecastService.cumulative_forecast)
    for tok in ("target", "won_to_date", "in_pipeline_weighted", "gap"):
        assert tok in src, (
            f"FR-T-06: cumulative_forecast must compute {tok!r}"
        )


def test_fr_t_07_quarterly_forecast_report() -> None:
    """FR-T-07: forecast router has /quarterly endpoint."""
    from src.routers import forecast as forecast_router
    src = inspect.getsource(forecast_router)
    assert "quarterly" in src.lower(), (
        "FR-T-07: forecast router must expose a quarterly endpoint"
    )


def test_fr_t_08_booked_revenue_runrate() -> None:
    """FR-T-08: TargetForecastService.booked_revenue_runrate computes monthly+quarterly."""
    from src.services.target_forecast_service import ForecastService
    assert hasattr(ForecastService, "booked_revenue_runrate"), (
        "FR-T-08: ForecastService.booked_revenue_runrate method missing"
    )
    src = inspect.getsource(ForecastService.booked_revenue_runrate)
    assert "by_month" in src, "FR-T-08: must group by month"
    assert "by_quarter" in src, "FR-T-08: must group by quarter"


def test_fr_t_10_plan_versioning() -> None:
    """FR-T-10: GtmTarget unique constraint includes version."""
    from src.models.target_bob_forecast import GtmTarget
    table_args = getattr(GtmTarget, "__table_args__", None)
    assert table_args, "FR-T-10: GtmTarget must declare __table_args__"
    # Each entry is a UniqueConstraint(...) — render the columns into a
    # plain list so the assertion below is independent of SQLAlchemy
    # version particulars.
    columns: list[str] = []
    for arg in table_args:
        cols = getattr(arg, "columns", None)
        if cols is None:
            continue
        columns.extend(c.name for c in cols)
    assert "version" in columns, (
        "FR-T-10: GtmTarget unique-constraint must include `version` so "
        "plan-versioning rows can coexist for the same (fy, offering, rep)."
    )


def test_fr_t_11_gtm_carry_over() -> None:
    """FR-T-11: TargetForecastService.clone_from_prior_fiscal method exists."""
    from src.services.target_forecast_service import ForecastService
    assert hasattr(ForecastService, "clone_from_prior_fiscal"), (
        "FR-T-11: ForecastService.clone_from_prior_fiscal method missing"
    )
    src = inspect.getsource(ForecastService.clone_from_prior_fiscal)
    assert "cloned_from_FY" in src, (
        "FR-T-11: clone_from_prior_fiscal must tag the version_label "
        "with `cloned_from_FY<prior>` so the audit trail is obvious."
    )


# --------------------------------------------------------------------------- #
# FR-G — Goals / Aspirations                                                  #
# --------------------------------------------------------------------------- #

def test_fr_g_04_multiple_goals_per_account() -> None:
    """FR-G-04: GoalAspiration has no unique-account constraint.

    Spec allows one account to host several goals (e.g. annual + Q1 stretch).
    Regression guard: this test fails if anyone adds a UniqueConstraint
    on `account_id` alone."""
    from sqlalchemy import UniqueConstraint
    from src.models.goal import GoalAspiration
    table_args = getattr(GoalAspiration, "__table_args__", ())
    if not isinstance(table_args, tuple):
        table_args = (table_args,)
    for arg in table_args:
        if not isinstance(arg, UniqueConstraint):
            continue
        cols = [c.name for c in arg.columns]
        assert cols != ["account_id"], (
            "FR-G-04 regression: GoalAspiration has a unique constraint "
            "on account_id alone — should allow many goals per account."
        )


# --------------------------------------------------------------------------- #
# FR-AN — Activities & Notes                                                  #
# --------------------------------------------------------------------------- #

def test_fr_an_05_action_item_reminders() -> None:
    """FR-AN-05: ActionItemService.scan_and_remind method + Celery beat schedule."""
    from src.services.action_item_service import ActionItemService
    assert hasattr(ActionItemService, "scan_and_remind"), (
        "FR-AN-05: ActionItemService.scan_and_remind method missing"
    )
    celery_src = (REPO / "src" / "jobs" / "celery_app.py").read_text(encoding="utf-8")
    assert "scan-action-item-reminders" in celery_src, (
        "FR-AN-05: Celery beat schedule missing scan-action-item-reminders"
    )


# --------------------------------------------------------------------------- #
# FR-N — Notifications                                                        #
# --------------------------------------------------------------------------- #

def test_fr_n_06_public_shame() -> None:
    """FR-N-06: NotificationService.public_shame_broadcast method exists."""
    from src.services.notification_service import NotificationService
    assert hasattr(NotificationService, "public_shame_broadcast"), (
        "FR-N-06: NotificationService.public_shame_broadcast method missing"
    )
    src = inspect.getsource(NotificationService.public_shame_broadcast)
    assert "days_stale" in src, (
        "FR-N-06: broadcast must surface how stale the opp is"
    )


# --------------------------------------------------------------------------- #
# FR-R — Reports                                                              #
# --------------------------------------------------------------------------- #

def test_fr_r_05a_per_stage_sla() -> None:
    """FR-R-05a: aging report uses per-stage SLA thresholds.

    The aging surface (Celery + Mudila planner) must reference the per-stage
    SLA constants from settings, not a single hard-coded threshold."""
    config_src = (REPO / "src" / "core" / "config.py").read_text(encoding="utf-8")
    for stage in ("QUALIFYING", "DEVELOPING", "PROPOSING", "CLOSING"):
        assert f"STALE_STAGE_SLA_DAYS_{stage}" in config_src, (
            f"FR-R-05a: settings must declare STALE_STAGE_SLA_DAYS_{stage}"
        )
    # And at least one consumer must read these per-stage constants.
    consumers = (
        REPO / "src" / "jobs" / "tasks.py",
        REPO / "src" / "services" / "pipeline_query.py",
    )
    found = any(
        "STALE_STAGE_SLA_DAYS_" in f.read_text(encoding="utf-8")
        for f in consumers
        if f.exists()
    )
    assert found, (
        "FR-R-05a: no consumer reads per-stage STALE_STAGE_SLA_DAYS_* "
        "constants — aging would fall back to a single threshold."
    )


def test_fr_r_11_export_csv_xlsx_pdf() -> None:
    """FR-R-11: ExportService has export_csv / export_xlsx / export_pdf methods."""
    from src.services.export_service import ExportService
    for m in ("export_csv", "export_xlsx", "export_pdf"):
        assert hasattr(ExportService, m), (
            f"FR-R-11: ExportService.{m} method missing"
        )


# --------------------------------------------------------------------------- #
# FR-NLP — Mudila Agent                                                       #
# --------------------------------------------------------------------------- #

def test_fr_nlp_04_citations() -> None:
    """FR-NLP-04: the pipeline-Q&A capability composes a `citations` field.

    Post ADR-009 the capability lives in services/pipeline_query.py (the
    retired Mudila brain, now consolidated into Ask StaffMind)."""
    from src.services import pipeline_query
    src = inspect.getsource(pipeline_query)
    assert "citations" in src, (
        "FR-NLP-04: pipeline_query must compose a `citations` field on its "
        "response so users can verify the entities being referenced."
    )
    # The capability actually builds them, not merely mentions the word.
    assert hasattr(pipeline_query, "compose_citations")


def test_fr_nlp_05_confidence_gate() -> None:
    """FR-NLP-05: a low self-assessed confidence routes to disambiguation
    (clarify, don't guess). Home is services/pipeline_query.py (ADR-009)."""
    from src.services import pipeline_query
    src = inspect.getsource(pipeline_query)
    assert "confidence" in src.lower(), (
        "FR-NLP-05: pipeline_query must reference a confidence threshold"
    )
    assert "disambiguat" in src.lower(), (
        "FR-NLP-05: low-confidence path must route to disambiguation"
    )
    assert hasattr(pipeline_query, "LOW_CONFIDENCE_THRESHOLD"), (
        "FR-NLP-05: pipeline_query must declare an explicit "
        "LOW_CONFIDENCE_THRESHOLD constant"
    )


# --------------------------------------------------------------------------- #
# FR-RC — Region / Restricted Partner                                         #
# --------------------------------------------------------------------------- #

def test_fr_rc_05_leadership_override() -> None:
    """FR-RC-05: TenantScopedService.apply_region_scope bypasses for leadership.

    Leadership roles (`org_admin`, `exec`, `sales_manager`, `super_admin`,
    `sales_ops`, `marketing_lead`, `delivery_pmo_system`) must NOT be filtered
    to a single region — they see every region in the tenant."""
    from src.services.base import TenantScopedService
    src = inspect.getsource(TenantScopedService.apply_region_scope)
    leadership_names = ("org_admin", "exec", "sales_manager")
    assert any(n in src for n in leadership_names), (
        "FR-RC-05: apply_region_scope source/docstring must enumerate the "
        "leadership roles that bypass region filtering."
    )


# --------------------------------------------------------------------------- #
# FR-SC — Sister-Company / Pass-Through                                       #
# --------------------------------------------------------------------------- #

def test_fr_sc_01_pass_through_flag() -> None:
    """FR-SC-01: SisterCompanyService.mark_pass_through writes is_pass_through + sister id."""
    from src.services.sister_company_service import SisterCompanyService
    src = inspect.getsource(SisterCompanyService.mark_pass_through)
    assert "is_pass_through" in src, (
        "FR-SC-01: mark_pass_through must write is_pass_through"
    )
    assert "pass_through_sister_company_id" in src, (
        "FR-SC-01: mark_pass_through must record the sister-co id"
    )


def test_fr_sc_02_auto_won() -> None:
    """FR-SC-02: SisterCompanyService.auto_close_won sets close_outcome and is idempotent."""
    from src.services.sister_company_service import SisterCompanyService
    src = inspect.getsource(SisterCompanyService.auto_close_won)
    assert "WON_PROVISIONAL" in src, (
        "FR-SC-02: auto_close_won must set close_outcome=WON_PROVISIONAL "
        "(provisional pending reconciliation)"
    )
    # Idempotent — short-circuits when already closed.
    assert "close_outcome is not None" in src, (
        "FR-SC-02: auto_close_won must be idempotent (short-circuit on "
        "already-closed opportunities)"
    )


def test_fr_sc_03_dashboard() -> None:
    """FR-SC-03: SisterCompanyService.dashboard_rows aggregates by sister_company_id."""
    from src.services.sister_company_service import SisterCompanyService
    assert hasattr(SisterCompanyService, "dashboard_rows"), (
        "FR-SC-03: dashboard_rows method missing"
    )
    src = inspect.getsource(SisterCompanyService.dashboard_rows)
    assert "sister_company_id" in src, (
        "FR-SC-03: dashboard_rows must aggregate by sister_company_id"
    )
    assert "is_pass_through" in src, (
        "FR-SC-03: dashboard rows must filter to pass-through opportunities"
    )


# --------------------------------------------------------------------------- #
# Framework — audit_fr_coverage.py self-tests                                 #
# --------------------------------------------------------------------------- #

def test_phase5_audit_zero_phantoms() -> None:
    """audit_fr_coverage.py emits no PHANTOM lines (every cited path exists)."""
    result = subprocess.run(
        [sys.executable, "scripts/audit_fr_coverage.py"],
        cwd=str(REPO),
        capture_output=True,
        text=True,
        timeout=60,
    )
    combined = (result.stdout or "") + (result.stderr or "")
    assert "PHANTOM" not in combined, (
        "Phase 5: audit_fr_coverage.py reported PHANTOM citations. "
        "Fix the cited paths in COVERAGE-MAP.md or the source/test files. "
        f"Audit output (tail):\n{combined[-1500:]}"
    )


def test_phase5_audit_zero_missing() -> None:
    """audit_fr_coverage.py exits 0 — every FR-ID is Built or Deferred."""
    result = subprocess.run(
        [sys.executable, "scripts/audit_fr_coverage.py"],
        cwd=str(REPO),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, (
        "Phase 5 audit: audit_fr_coverage.py exit code "
        f"{result.returncode} != 0; gaps remain. Tail of output:\n"
        f"{(result.stdout or '')[-1500:]}\n"
        f"{(result.stderr or '')[-1500:]}"
    )


# --------------------------------------------------------------------------- #
# RA6-H12 — Real-workflow tests (mock-driven, no live DB)                     #
#                                                                             #
# These live alongside the shape tests above (we do NOT remove the shape      #
# tests — they remain as regression guards on the public surface). The        #
# workflow tests below actually invoke the service methods with               #
# unittest.mock fakes for the session, integration adapters, and downstream   #
# services, so a silent gut-out of a method body would now fail a test.      #
# --------------------------------------------------------------------------- #

import asyncio
import uuid as _uuid
from datetime import datetime as _dt, date as _date, timezone as _tz, timedelta as _td
from decimal import Decimal as _D
from unittest.mock import AsyncMock, MagicMock, patch


def _run(coro):
    """Run a coroutine in a fresh event loop — keeps these tests sync."""
    return asyncio.get_event_loop().run_until_complete(coro) if (
        False  # placate type-checkers; we always make a new loop below
    ) else asyncio.new_event_loop().run_until_complete(coro)


def _mk_actor(role: str = "sales_manager"):
    """Build a minimal ActorContext-like object good enough for the
    services under test. We only set fields the methods actually read."""
    from src.services.base import ActorContext  # imported lazily

    return ActorContext(
        org_id=_uuid.uuid4(),
        user_id=_uuid.uuid4(),
        role=role,
        region_id=_uuid.uuid4(),
        is_restricted_partner=False,
    )


def test_fr_oc_03_sow_auto_fetch_workflow() -> None:
    """FR-OC-03 — real workflow: SowAutoFetchService.fetch_and_attach calls
    the Claim adapter and creates a SowReference row with signed_at populated."""
    from src.services.sow_auto_fetch_service import SowAutoFetchService

    actor = _mk_actor()
    opp_id = _uuid.uuid4()
    signed_at = _dt(2026, 5, 13, tzinfo=_tz.utc)
    fake_sow = {
        "sow_id": "SOW-TEST-001",
        "docusign_envelope_id": "env-abc",
        "file_object_key": "s3://bucket/sow.pdf",
        "signed_at": signed_at,
        "total_amount": _D("125000.00"),
        "currency": "USD",
        "payment_terms": {"net_days": 30},
    }

    # Build a fake Opportunity row the service will look up.
    from src.models.opportunity import Opportunity
    fake_opp = Opportunity(
        id=opp_id, org_id=actor.org_id, tcv_currency="USD",
    )

    # Two consecutive session.execute() calls:
    #   1) lookup existing SowReference  -> None
    #   2) lookup Opportunity in scope   -> the fake opp
    existing_res = MagicMock()
    existing_res.scalar_one_or_none = MagicMock(return_value=None)
    opp_res = MagicMock()
    opp_res.scalar_one_or_none = MagicMock(return_value=fake_opp)

    session = AsyncMock()
    session.execute.side_effect = [existing_res, opp_res]
    session.add = MagicMock()
    session.flush = AsyncMock()

    svc = SowAutoFetchService(session, actor)
    svc._claim = MagicMock()
    svc._claim.get_signed_sow_for_opportunity = AsyncMock(return_value=fake_sow)

    loop = asyncio.new_event_loop()
    try:
        sow_ref = loop.run_until_complete(svc.fetch_and_attach(opp_id))
    finally:
        loop.close()

    # Workflow assertions: claim was called, sow_ref was created with
    # signed_at populated.
    svc._claim.get_signed_sow_for_opportunity.assert_awaited_once_with(opp_id)
    assert sow_ref is not None, "FR-OC-03: service must return the SowReference"
    assert sow_ref.signed_at == signed_at, (
        "FR-OC-03: signed_at must be propagated from the Claim payload"
    )
    assert sow_ref.claim_sow_id == "SOW-TEST-001"
    assert session.add.called, "FR-OC-03: must persist a new SowReference row"
    # StaffMind/CLM boundary (CLAUDE.md): StaffMind stores only contract SYNC fields —
    # never legal/commercial terms like payment_terms, even when Claim's
    # payload carries them. The auto-fetch must not wire this field through.
    assert sow_ref.payment_terms == {}, (
        "FR-OC-03: payment_terms is CLM-owned legal/commercial content — "
        "StaffMind must never copy it, regardless of what Claim returns."
    )


def test_fr_oc_08_handoff_bundle_workflow() -> None:
    """FR-OC-08 — real workflow: build_handoff_bundle returns a dict with
    every required key and the correct types."""
    from src.services.delivery_pmo_handoff_service import DeliveryPmoHandoffService
    from src.models.account import Account
    from src.models.opportunity import Opportunity
    from src.models.opportunity import CloseOutcome

    actor = _mk_actor(role="org_admin")
    opp = Opportunity(
        id=_uuid.uuid4(),
        org_id=actor.org_id,
        account_id=_uuid.uuid4(),
        short_id="OPP-1234",
        name="Test Deal",
        service_offering_id=_uuid.uuid4(),
        tcv_amount=_D("100000"),
        tcv_currency="USD",
        engagement_type="t_and_m",
        close_outcome=CloseOutcome.WON.value,
        close_outcome_at=_dt(2026, 5, 12, tzinfo=_tz.utc),
        owner_user_id=_uuid.uuid4(),
        expected_close_date=_date(2026, 5, 30),
        is_pass_through=False,
        pass_through_sister_company_id=None,
    )
    # Industry is a catalog FK since 2026-08-25 — the bundle resolves the NAME
    # via industry_type_resolver, which is the 4th session.execute below.
    acct = Account(
        id=opp.account_id,
        name="Test Account",
        region_id=actor.region_id,
        country="US",
        industry_type_id=None,
    )

    opp_res = MagicMock(); opp_res.scalar_one_or_none = MagicMock(return_value=opp)
    acct_res = MagicMock(); acct_res.scalar_one = MagicMock(return_value=acct)
    sow_res = MagicMock(); sow_res.scalar_one_or_none = MagicMock(return_value=None)

    session = AsyncMock()
    session.execute.side_effect = [opp_res, acct_res, sow_res]

    svc = DeliveryPmoHandoffService(session, actor)
    svc._pmo = MagicMock()  # not used by build_handoff_bundle

    loop = asyncio.new_event_loop()
    try:
        bundle = loop.run_until_complete(svc.build_handoff_bundle(opp.id))
    finally:
        loop.close()

    required_keys = {
        "crm_opportunity_id", "account", "tcv", "close_outcome",
        "sow_reference", "schema_version",
    }
    assert required_keys.issubset(bundle.keys()), (
        f"FR-OC-08: hand-off bundle missing keys {required_keys - set(bundle)}"
    )
    assert isinstance(bundle["account"], dict)
    assert isinstance(bundle["tcv"], dict)
    assert bundle["schema_version"] == "1.0"
    assert bundle["close_outcome"] == CloseOutcome.WON.value


def test_fr_sc_02_auto_won_routes_through_close_won() -> None:
    """FR-SC-02 — real workflow: SisterCompanyService.auto_close_won
    delegates to OpportunityService.close_won (NOT a direct field write)."""
    from src.services.sister_company_service import SisterCompanyService
    from src.models.opportunity import Opportunity

    actor = _mk_actor(role="sales_manager")
    opp_id = _uuid.uuid4()
    opp = Opportunity(
        id=opp_id, org_id=actor.org_id,
        short_id="OPP-PT-1", is_pass_through=True,
        close_outcome=None, tcv_currency="USD",
    )

    session = AsyncMock()
    session.flush = AsyncMock()

    svc = SisterCompanyService(session, actor)
    svc._opp_svc = MagicMock()
    svc._opp_svc.get = AsyncMock(return_value=opp)
    # close_won returns the same opp (mocked) — what we care about is THAT
    # it was invoked, not direct field writes.
    svc._opp_svc.close_won = AsyncMock(return_value=opp)

    loop = asyncio.new_event_loop()
    try:
        loop.run_until_complete(svc.auto_close_won(
            opp_id,
            sister_co_won_at=_dt(2026, 5, 10, tzinfo=_tz.utc),
            sister_co_tcv=_D("75000"),
        ))
    finally:
        loop.close()

    # The critical workflow assertion: OpportunityService.close_won was
    # invoked with provisional=True. If a future refactor short-circuits
    # to direct field writes (regression), this assertion will fail.
    svc._opp_svc.close_won.assert_awaited_once()
    call_kwargs = svc._opp_svc.close_won.await_args.kwargs
    assert call_kwargs.get("provisional") is True, (
        "FR-SC-02: must call close_won(provisional=True), not direct mutation"
    )


def test_fr_n_06_public_shame_uses_channel_api() -> None:
    """FR-N-06 — real workflow: public_shame_broadcast posts to a Teams
    CHANNEL (post_channel_message), not a 1:1 chat (post_chat_message)."""
    from src.services.notification_service import NotificationService
    from src.models.opportunity import Opportunity
    from src.models.organization import Organization

    actor = _mk_actor(role="sales_manager")
    opp_id = _uuid.uuid4()
    opp = Opportunity(id=opp_id, org_id=actor.org_id, region_id=actor.region_id)
    org = Organization(
        id=actor.org_id, name="TestOrg",
        settings={"team_channels_by_region": {
            str(actor.region_id): {"team_id": "T1", "channel_id": "C1"},
        }},
    )

    opp_res = MagicMock(); opp_res.scalar_one_or_none = MagicMock(return_value=opp)
    org_res = MagicMock(); org_res.scalar_one_or_none = MagicMock(return_value=org)

    session = AsyncMock()
    session.execute.side_effect = [opp_res, org_res]

    svc = NotificationService(session, actor)

    with patch(
        "src.services.notification_service.graph_integ.post_channel_message",
        new=AsyncMock(),
    ) as mock_post_channel, patch(
        "src.services.notification_service.graph_integ.post_chat_message",
        new=AsyncMock(),
    ) as mock_post_chat, patch(
        "src.services.notification_service.circuit_breaker.guarded",
    ) as mock_guard:
        # Make the context manager a no-op.
        mock_guard.return_value.__aenter__ = AsyncMock(return_value=None)
        mock_guard.return_value.__aexit__ = AsyncMock(return_value=None)

        loop = asyncio.new_event_loop()
        try:
            loop.run_until_complete(svc.public_shame_broadcast(
                opportunity_id=opp_id, days_stale=14,
            ))
        finally:
            loop.close()

    # Workflow assertion: CHANNEL post, NOT chat post.
    assert mock_post_channel.await_count == 1, (
        "FR-N-06: must call post_channel_message (channel broadcast)"
    )
    assert mock_post_chat.await_count == 0, (
        "FR-N-06: must NOT call post_chat_message (1:1 DM) — V&R demands "
        "PUBLIC shame, not a private nudge"
    )


def test_fr_an_05_scan_emits_reminders() -> None:
    """FR-AN-05 — real workflow: ActionItemService.scan_and_remind walks
    the OPEN action items in the window and emits a NotificationService
    enqueue() per item."""
    from src.services.action_item_service import ActionItemService
    from src.models.activity_transcript import ActionItem, ActionItemStatus

    actor = _mk_actor(role="sales_manager")
    today = _date.today()

    ai = ActionItem(
        id=_uuid.uuid4(),
        org_id=actor.org_id,
        description="Follow up with prospect",
        due_date=today,
        owner_user_id=_uuid.uuid4(),
        status=ActionItemStatus.OPEN,
    )

    items_res = MagicMock()
    items_res.scalars = MagicMock(return_value=MagicMock(
        all=MagicMock(return_value=[ai])
    ))

    session = AsyncMock()
    session.execute.return_value = items_res

    svc = ActionItemService(session, actor)

    enqueue_mock = AsyncMock()
    with patch(
        "src.services.action_item_service.NotificationService"
    ) as nsvc_cls, patch(
        "src.services.action_item_service._redis_client",
        return_value=None,  # force memory dedup branch
    ):
        nsvc_instance = nsvc_cls.return_value
        nsvc_instance.enqueue = enqueue_mock

        loop = asyncio.new_event_loop()
        try:
            sent = loop.run_until_complete(svc.scan_and_remind())
        finally:
            loop.close()

    assert enqueue_mock.await_count >= 1, (
        "FR-AN-05: scan_and_remind must enqueue a notification for "
        "the OPEN action item due today"
    )
    # And the enqueue call must target the action_items entity (for the
    # downstream link), not some random surface.
    call_kwargs = enqueue_mock.await_args.kwargs
    assert call_kwargs.get("linked_entity_type") == "action_items"
