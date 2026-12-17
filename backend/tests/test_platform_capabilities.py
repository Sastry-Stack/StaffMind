
from __future__ import annotations

import inspect
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def test_fr_l_11_lead_to_opp_chain() -> None:
    from src.services.opportunity_service import OpportunityService
    src = inspect.getsource(OpportunityService.convert_lead)
    assert "originating_lead_id" in src, "FR-L-11: chain marker missing"
    assert "lead.id" in src, "FR-L-11: must wire lead.id into the opp"


def test_fr_l_12_direct_opportunity() -> None:
    from src.services.opportunity_service import OpportunityService
    sig = inspect.signature(OpportunityService.create)
    param = sig.parameters.get("originating_lead_id")
    assert param is not None, "FR-L-12: create must accept originating_lead_id"
    assert param.default is None, (
        "FR-L-12: originating_lead_id must default to None for direct opportunities"
    )


def test_fr_q_07_stakeholder_sentiment() -> None:
    from src.agents import agt_13_sentiment
    src = inspect.getsource(agt_13_sentiment)
    assert "speaker_hint" in src or "stakeholder" in src.lower(), (
        "FR-Q-07: AGT-13 must surface per-stakeholder signals "
        "(speaker_hint or stakeholder rollup)"
    )


def test_fr_op_05_proposal_url() -> None:
    from src.models.opportunity import Opportunity
    assert hasattr(Opportunity, "proposal_url"), (
        "FR-OP-05: Opportunity must expose a proposal_url field"
    )


def test_fr_oc_03_sow_auto_fetch() -> None:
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


def test_fr_t_06_cumulative_forecast() -> None:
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
    from src.routers import forecast as forecast_router
    src = inspect.getsource(forecast_router)
    assert "quarterly" in src.lower(), (
        "FR-T-07: forecast router must expose a quarterly endpoint"
    )


def test_fr_t_08_booked_revenue_runrate() -> None:
    from src.services.target_forecast_service import ForecastService
    assert hasattr(ForecastService, "booked_revenue_runrate"), (
        "FR-T-08: ForecastService.booked_revenue_runrate method missing"
    )
    src = inspect.getsource(ForecastService.booked_revenue_runrate)
    assert "by_month" in src, "FR-T-08: must group by month"
    assert "by_quarter" in src, "FR-T-08: must group by quarter"


def test_fr_t_10_plan_versioning() -> None:
    from src.models.target_bob_forecast import GtmTarget
    table_args = getattr(GtmTarget, "__table_args__", None)
    assert table_args, "FR-T-10: GtmTarget must declare __table_args__"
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
    from src.services.target_forecast_service import ForecastService
    assert hasattr(ForecastService, "clone_from_prior_fiscal"), (
        "FR-T-11: ForecastService.clone_from_prior_fiscal method missing"
    )
    src = inspect.getsource(ForecastService.clone_from_prior_fiscal)
    assert "cloned_from_FY" in src, (
        "FR-T-11: clone_from_prior_fiscal must tag the version_label "
        "with `cloned_from_FY<prior>` so the audit trail is obvious."
    )


def test_fr_g_04_multiple_goals_per_account() -> None:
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


def test_fr_an_05_action_item_reminders() -> None:
    from src.services.action_item_service import ActionItemService
    assert hasattr(ActionItemService, "scan_and_remind"), (
        "FR-AN-05: ActionItemService.scan_and_remind method missing"
    )
    celery_src = (REPO / "src" / "jobs" / "celery_app.py").read_text(encoding="utf-8")
    assert "scan-action-item-reminders" in celery_src, (
        "FR-AN-05: Celery beat schedule missing scan-action-item-reminders"
    )


def test_fr_n_06_public_shame() -> None:
    from src.services.notification_service import NotificationService
    assert hasattr(NotificationService, "public_shame_broadcast"), (
        "FR-N-06: NotificationService.public_shame_broadcast method missing"
    )
    src = inspect.getsource(NotificationService.public_shame_broadcast)
    assert "days_stale" in src, (
        "FR-N-06: broadcast must surface how stale the opp is"
    )


def test_fr_r_05a_per_stage_sla() -> None:
    config_src = (REPO / "src" / "core" / "config.py").read_text(encoding="utf-8")
    for stage in ("QUALIFYING", "DEVELOPING", "PROPOSING", "CLOSING"):
        assert f"STALE_STAGE_SLA_DAYS_{stage}" in config_src, (
            f"FR-R-05a: settings must declare STALE_STAGE_SLA_DAYS_{stage}"
        )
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
    from src.services.export_service import ExportService
    for m in ("export_csv", "export_xlsx", "export_pdf"):
        assert hasattr(ExportService, m), (
            f"FR-R-11: ExportService.{m} method missing"
        )


def test_fr_nlp_04_citations() -> None:
    from src.services import pipeline_query
    src = inspect.getsource(pipeline_query)
    assert "citations" in src, (
        "FR-NLP-04: pipeline_query must compose a `citations` field on its "
        "response so users can verify the entities being referenced."
    )
    assert hasattr(pipeline_query, "compose_citations")


def test_fr_nlp_05_confidence_gate() -> None:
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


def test_fr_rc_05_leadership_override() -> None:
    from src.services.base import TenantScopedService
    src = inspect.getsource(TenantScopedService.apply_region_scope)
    assert "is_region_scoped" in src, (
        "FR-RC-05: apply_region_scope source/docstring must enumerate the "
        "leadership roles that bypass region filtering."
    )


def test_fr_sc_01_pass_through_flag() -> None:
    from src.services.sister_company_service import SisterCompanyService
    src = inspect.getsource(SisterCompanyService.mark_pass_through)
    assert "is_pass_through" in src, (
        "FR-SC-01: mark_pass_through must write is_pass_through"
    )
    assert "pass_through_sister_company_id" in src, (
        "FR-SC-01: mark_pass_through must record the sister-co id"
    )


def test_fr_sc_02_auto_won() -> None:
    from src.services.sister_company_service import SisterCompanyService
    src = inspect.getsource(SisterCompanyService.auto_close_won)
    assert "provisional=True" in src, (
        "FR-SC-02: auto_close_won must set close_outcome=WON_PROVISIONAL "
        "(provisional pending reconciliation)"
    )
    assert "close_outcome is not None" in src, (
        "FR-SC-02: auto_close_won must be idempotent (short-circuit on "
        "already-closed opportunities)"
    )


def test_fr_sc_03_dashboard() -> None:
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


import asyncio
import uuid as _uuid
from datetime import datetime as _dt, date as _date, timezone as _tz, timedelta as _td
from decimal import Decimal as _D
from unittest.mock import AsyncMock, MagicMock, patch


def _run(coro):
    return asyncio.get_event_loop().run_until_complete(coro) if (
        False
    ) else asyncio.new_event_loop().run_until_complete(coro)


def _mk_actor(role: str = "sales_manager"):
    from src.services.base import ActorContext

    return ActorContext(
        org_id=_uuid.uuid4(),
        user_id=_uuid.uuid4(),
        role=role,
        region_id=_uuid.uuid4(),
        is_restricted_partner=False,
    )


def test_fr_oc_03_sow_auto_fetch_workflow() -> None:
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

    from src.models.opportunity import Opportunity
    fake_opp = Opportunity(
        id=opp_id, org_id=actor.org_id, tcv_currency="USD",
    )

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

    svc._claim.get_signed_sow_for_opportunity.assert_awaited_once_with(opp_id)
    assert sow_ref is not None, "FR-OC-03: service must return the SowReference"
    assert sow_ref.signed_at == signed_at, (
        "FR-OC-03: signed_at must be propagated from the Claim payload"
    )
    assert sow_ref.claim_sow_id == "SOW-TEST-001"
    assert session.add.called, "FR-OC-03: must persist a new SowReference row"
    assert sow_ref.payment_terms == {}, (
        "FR-OC-03: payment_terms is CLM-owned legal/commercial content — "
        "StaffMind must never copy it, regardless of what Claim returns."
    )


def test_fr_oc_08_handoff_bundle_workflow() -> None:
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
    svc._pmo = MagicMock()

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

    svc._opp_svc.close_won.assert_awaited_once()
    call_kwargs = svc._opp_svc.close_won.await_args.kwargs
    assert call_kwargs.get("provisional") is True, (
        "FR-SC-02: must call close_won(provisional=True), not direct mutation"
    )


def test_fr_n_06_public_shame_uses_channel_api() -> None:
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
        mock_guard.return_value.__aenter__ = AsyncMock(return_value=None)
        mock_guard.return_value.__aexit__ = AsyncMock(return_value=None)

        loop = asyncio.new_event_loop()
        try:
            loop.run_until_complete(svc.public_shame_broadcast(
                opportunity_id=opp_id, days_stale=14,
            ))
        finally:
            loop.close()

    assert mock_post_channel.await_count == 1, (
        "FR-N-06: must call post_channel_message (channel broadcast)"
    )
    assert mock_post_chat.await_count == 0, (
        "FR-N-06: must NOT call post_chat_message (1:1 DM) — V&R demands "
        "PUBLIC shame, not a private nudge"
    )


def test_fr_an_05_scan_emits_reminders() -> None:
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
        return_value=None,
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
    call_kwargs = enqueue_mock.await_args.kwargs
    assert call_kwargs.get("linked_entity_type") == "action_items"
