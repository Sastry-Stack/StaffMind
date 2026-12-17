
from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from src.core.config import get_settings
from src.core.logging import get_logger
from src.db.session import get_session_factory
from src.jobs.celery_app import celery_app
from src.models.agent_decision import NotificationChannel
from src.models.lead import Lead, LeadStatus
from src.models.opportunity import Opportunity, OppStage
from src.services.base import ActorContext
from src.services.notification_service import NotificationService
from src.services.opportunity_service import OpportunityService
from src.services.system_actor import (
    active_org_ids,
    report_missing_actor,
    system_actor_for_org,
)

log = get_logger(__name__)


def _run(coro):
    async def _wrapped():
        from src.db.session import close_engine

        try:
            return await coro
        finally:
            await close_engine()

    return asyncio.run(_wrapped())


async def _system_actor(session, org_id: uuid.UUID) -> ActorContext | None:
    actor = await system_actor_for_org(session, org_id)
    if actor is None:
        await report_missing_actor(org_id, task_name="fleet")
    return actor


SERVICES_TRUTH_JOBS: tuple[str, ...] = (
    "_scan_stale_leads_all_orgs",
    "_scan_stale_stages_all_orgs",
    "_bob_snapshot_refresh_all_orgs",
    "_claim_status_refresh_all_orgs",
    "_forecast_drift_watchdog_all_orgs",
    "_snapshot_revenue_all_orgs",
    "_autonomous_ops_nightly_all_orgs",
)


def services_session():
    from src.core.division import SERVICES
    from src.db.division_scope import set_session_division

    session = get_session_factory()()
    set_session_division(session, SERVICES)
    return session


@celery_app.task(name="src.jobs.tasks.dispatch_pending_notifications_all_orgs")
def dispatch_pending_notifications_all_orgs() -> dict[str, int]:
    return _run(_dispatch_pending_notifications_all_orgs())


async def _dispatch_pending_notifications_all_orgs() -> dict[str, int]:
    totals = {"sent": 0, "failed": 0, "scanned": 0}
    async with get_session_factory()() as session:
        org_ids = await active_org_ids(session)
    for org_id in org_ids:
        async with get_session_factory()() as s:
            try:
                actor = await _system_actor(s, org_id)
                if actor is None:
                    continue
                svc = NotificationService(s, actor)
                res = await svc.dispatch_pending(max_batch=50)
                await s.commit()
                for k, v in res.items():
                    totals[k] += v
            except Exception as exc:
                await s.rollback()
                log.warning("celery.dispatch_notifications.org_failed",
                            org_id=str(org_id), error=str(exc))
    log.info("celery.dispatch_pending_notifications.totals", **totals)
    return totals


@celery_app.task(name="src.jobs.tasks.scan_stale_leads_all_orgs")
def scan_stale_leads_all_orgs() -> dict[str, int]:
    return _run(_scan_stale_leads_all_orgs())


async def _scan_stale_leads_all_orgs() -> dict[str, int]:
    cfg = get_settings()
    cutoff = datetime.now(UTC) - timedelta(days=cfg.STALE_LEAD_SLA_DAYS)
    totals = {"alerts_enqueued": 0, "orgs_scanned": 0}
    async with services_session() as session:
        org_ids = await active_org_ids(session)
    from src.services.action_item_service import _redis_client

    r = _redis_client()
    for org_id in org_ids:
        async with services_session() as s:
          try:
            actor = await _system_actor(s, org_id)
            if actor is None:
                continue
            stale = (await s.execute(
                select(Lead)
                .where(Lead.org_id == org_id)
                .where(Lead.is_deleted.is_(False))
                .where(Lead.status.in_([LeadStatus.NEW, LeadStatus.ATTEMPTING_CONTACT, LeadStatus.ENGAGED]))
                .where(Lead.first_contact_at.is_(None))
                .where(Lead.created_at < cutoff)
                .where(Lead.owner_user_id.is_not(None))
            )).scalars().all()
            nsvc = NotificationService(s, actor)
            for lead in stale:
                if r is not None:
                    try:
                        if not r.set(f"stale_lead_nag:{lead.id}", "1",
                                     nx=True, ex=24 * 3600):
                            continue
                    except Exception:
                        pass
                await nsvc.enqueue(
                    recipient_user_id=lead.owner_user_id,
                    channel=NotificationChannel.TEAMS,
                    title=f"Stale lead: {lead.subject[:80]}",
                    body=(
                        f"This lead has had no first contact in "
                        f"{cfg.STALE_LEAD_SLA_DAYS} days. Please reach out "
                        f"or close-without-conversion with a reason."
                    ),
                    linked_entity_type="leads",
                    linked_entity_id=lead.id,
                )
                totals["alerts_enqueued"] += 1
            await s.commit()
            totals["orgs_scanned"] += 1
          except Exception as exc:
            await s.rollback()
            log.warning("celery.scan_stale_leads.org_failed",
                        org_id=str(org_id), error=str(exc))
    log.info("celery.scan_stale_leads.totals", **totals)
    return totals


@celery_app.task(name="src.jobs.tasks.scan_stale_stages_all_orgs")
def scan_stale_stages_all_orgs() -> dict[str, int]:
    return _run(_scan_stale_stages_all_orgs())


async def _supersede_pending_nudges(svc, opportunity_id) -> int:
    from src.models.agent_decision import AgentDecision, HitlStatus

    rows = (
        (
            await svc.session.execute(
                select(AgentDecision).where(
                    AgentDecision.org_id == svc.org_id,
                    AgentDecision.agent_id == "AGT-07",
                    AgentDecision.linked_entity_id == opportunity_id,
                    AgentDecision.hitl_status == HitlStatus.PENDING,
                )
            )
        )
        .scalars()
        .all()
    )
    for row in rows:
        row.hitl_status = HitlStatus.NOT_REQUIRED
    if rows:
        await svc.write_audit(
            action="agent.AGT-07.nudges_superseded",
            entity_type="opportunities",
            entity_id=opportunity_id,
            context={"count": len(rows)},
        )
    return len(rows)


async def _scan_stale_stages_all_orgs() -> dict[str, int]:
    cfg = get_settings()
    now = datetime.now(UTC)
    sla_map = {
        OppStage.QUALIFYING: cfg.STALE_STAGE_SLA_DAYS_QUALIFYING,
        OppStage.DEVELOPING: cfg.STALE_STAGE_SLA_DAYS_DEVELOPING,
        OppStage.PROPOSING: cfg.STALE_STAGE_SLA_DAYS_PROPOSING,
        OppStage.CLOSING: cfg.STALE_STAGE_SLA_DAYS_CLOSING,
    }
    totals = {"alerts_enqueued": 0, "orgs_scanned": 0}
    async with services_session() as session:
        org_ids = await active_org_ids(session)
    from src.services.action_item_service import _redis_client

    r = _redis_client()
    for org_id in org_ids:
        async with services_session() as s:
          try:
            actor = await _system_actor(s, org_id)
            if actor is None:
                continue
            nsvc = NotificationService(s, actor)
            for stage, sla_days in sla_map.items():
                cutoff = now - timedelta(days=sla_days)
                stuck = (await s.execute(
                    select(Opportunity)
                    .where(Opportunity.org_id == org_id)
                    .where(Opportunity.is_deleted.is_(False))
                    .where(Opportunity.close_outcome.is_(None))
                    .where(Opportunity.stage == stage)
                    .where(Opportunity.stage_changed_at < cutoff)
                )).scalars().all()
                from src.agents.agt_07_stale_stage import StaleStageRationaleAgent
                rationale_agent = StaleStageRationaleAgent(s, actor)
                for opp in stuck:
                    if r is not None:
                        try:
                            if not r.set(f"stale_stage_nag:{opp.id}", "1",
                                         nx=True, ex=24 * 3600):
                                continue
                        except Exception:
                            pass
                    try:
                        await _supersede_pending_nudges(nsvc, opp.id)
                    except Exception:
                        pass
                    try:
                        rat_result = await rationale_agent.run(
                            opportunity_id=opp.id,
                            sla_days=sla_days,
                            linked_entity_type="opportunities",
                            linked_entity_id=opp.id,
                        )
                        body_text = (
                            f"{rat_result.output.get('rationale', '')}\n\n"
                            f"(AGT-07 confidence: "
                            f"{rat_result.confidence:.2f})"
                        )
                    except Exception:
                        body_text = (
                            f"{opp.name} has been in {stage.value} for "
                            f"more than {sla_days} days. Update stage, "
                            f"log an activity, or close-lost with a reason."
                        )
                    await nsvc.enqueue(
                        recipient_user_id=opp.owner_user_id,
                        channel=NotificationChannel.TEAMS,
                        title=f"Stale stage: {opp.short_id} stuck in {stage.value}",
                        body=body_text,
                        linked_entity_type="opportunities",
                        linked_entity_id=opp.id,
                    )
                    totals["alerts_enqueued"] += 1
            await s.commit()
            totals["orgs_scanned"] += 1
          except Exception as exc:
            await s.rollback()
            log.warning("celery.scan_stale_stages.org_failed",
                        org_id=str(org_id), error=str(exc))
    log.info("celery.scan_stale_stages.totals", **totals)
    return totals


@celery_app.task(name="src.jobs.tasks.bob_snapshot_refresh_all_orgs")
def bob_snapshot_refresh_all_orgs() -> dict[str, int]:
    return _run(_bob_snapshot_refresh_all_orgs())


async def _bob_snapshot_refresh_all_orgs() -> dict[str, int]:
    from src.services.bob_snapshot_service import BobSnapshotService
    totals = {"rows": 0, "orgs": 0, "failed": 0}
    async with services_session() as session:
        org_ids = await active_org_ids(session)
    for org_id in org_ids:
        async with services_session() as s:
            actor = await _system_actor(s, org_id)
            if actor is None:
                continue
            svc = BobSnapshotService(s, actor)
            try:
                res = await svc.upsert_from_delivery()
                totals["rows"] += res.get("rows", 0)
                await s.commit()
            except Exception as exc:
                log.warning("celery.bob_refresh.failed", org=str(org_id), error=str(exc))
                totals["failed"] += 1
            totals["orgs"] += 1
    log.info("celery.bob_snapshot_refresh.totals", **totals)
    return totals


@celery_app.task(name="src.jobs.tasks.claim_status_refresh_all_orgs")
def claim_status_refresh_all_orgs() -> dict[str, int]:
    return _run(_claim_status_refresh_all_orgs())


async def _claim_status_refresh_all_orgs() -> dict[str, int]:
    from src.models.opportunity import Opportunity
    from src.services.claim_status_service import ClaimStatusService
    totals = {"opps_scanned": 0, "refreshed": 0, "failed": 0, "orgs": 0}
    async with services_session() as session:
        org_ids = await active_org_ids(session)
    for org_id in org_ids:
        async with services_session() as s:
            actor = await _system_actor(s, org_id)
            if actor is None:
                continue
            active_opps = (await s.execute(
                select(Opportunity)
                .where(Opportunity.org_id == org_id)
                .where(Opportunity.is_deleted.is_(False))
                .where(Opportunity.close_outcome.is_(None))
            )).scalars().all()
            svc = ClaimStatusService(s, actor)
            for opp in active_opps:
                totals["opps_scanned"] += 1
                try:
                    await svc.refresh_for_opportunity(opp.id)
                    totals["refreshed"] += 1
                except Exception as exc:
                    log.warning(
                        "celery.claim_refresh.opp_failed",
                        opp=str(opp.id), error=str(exc),
                    )
                    totals["failed"] += 1
            await s.commit()
            totals["orgs"] += 1
    log.info("celery.claim_status_refresh.totals", **totals)
    return totals


@celery_app.task(name="src.jobs.tasks.fx_rate_refresh")
def fx_rate_refresh() -> dict[str, int]:
    return _run(_fx_rate_refresh())


async def _fx_rate_refresh() -> dict[str, int]:
    from src.services.fx_rate_service import FxRateService
    totals = {"orgs": 0, "failed": 0}
    async with get_session_factory()() as session:
        org_ids = await active_org_ids(session)
    for org_id in org_ids:
        async with get_session_factory()() as s:
            actor = await _system_actor(s, org_id)
            if actor is None:
                continue
            try:
                await FxRateService(s, actor).refresh()
                await s.commit()
            except Exception as exc:
                log.warning("celery.fx_refresh.failed", org=str(org_id), error=str(exc))
                totals["failed"] += 1
            totals["orgs"] += 1
    log.info("celery.fx_rate_refresh.totals", **totals)
    return totals


@celery_app.task(name="src.jobs.tasks.scan_action_item_reminders")
def scan_action_item_reminders() -> dict[str, int]:
    return _run(_scan_action_item_reminders())


async def _scan_action_item_reminders() -> dict[str, int]:
    from src.services.action_item_service import ActionItemService

    totals = {"sent": 0, "orgs": 0, "failed": 0}
    async with get_session_factory()() as session:
        org_ids = await active_org_ids(session)
    for org_id in org_ids:
        async with get_session_factory()() as s:
            actor = await _system_actor(s, org_id)
            if actor is None:
                continue
            try:
                sent = await ActionItemService(s, actor).scan_and_remind()
                totals["sent"] += sent
                await s.commit()
            except Exception as exc:
                log.warning(
                    "celery.scan_action_item_reminders.failed",
                    org=str(org_id), error=str(exc),
                )
                totals["failed"] += 1
            totals["orgs"] += 1
    log.info("celery.scan_action_item_reminders.totals", **totals)
    return totals


@celery_app.task(name="src.jobs.tasks.process_transcript")
def process_transcript(org_id: str, transcript_id: str) -> dict[str, int]:
    return _run(_process_transcript(uuid.UUID(org_id), uuid.UUID(transcript_id)))


async def _process_transcript(org_id: uuid.UUID, transcript_id: uuid.UUID) -> dict[str, int]:
    from src.services.transcript_service import TranscriptService

    async with get_session_factory()() as s:
        actor = await _system_actor(s, org_id)
        if actor is None:
            return {"no_actor": 1}
        svc = TranscriptService(s, actor)
        result = await svc.process(transcript_id)
        await s.commit()
    log.info("celery.process_transcript.done", **result)
    return result


class ResearchRowNotYetVisible(Exception):
    pass


RESEARCH_RUN_MAX_RETRIES = 3
RESEARCH_RUN_RETRY_COUNTDOWN = 5


@celery_app.task(name="src.jobs.tasks.research_run", bind=True, max_retries=RESEARCH_RUN_MAX_RETRIES)
def research_run(
    self, org_id: str, subject_id: str, trigger: str, run_id: str | None = None
) -> dict[str, str]:
    try:
        return _run(
            _research_run(
                uuid.UUID(org_id), uuid.UUID(subject_id), trigger,
                uuid.UUID(run_id) if run_id else None,
                final=self.request.retries >= RESEARCH_RUN_MAX_RETRIES,
            )
        )
    except ResearchRowNotYetVisible as exc:
        raise self.retry(exc=exc, countdown=RESEARCH_RUN_RETRY_COUNTDOWN) from exc


async def _research_run(
    org_id: uuid.UUID,
    subject_id: uuid.UUID,
    trigger: str,
    run_id: uuid.UUID | None,
    *,
    final: bool = True,
) -> dict[str, str]:
    from src.core.exceptions import NotFound
    from src.integrations.research_sources import live_sources_for_org
    from src.services.llm_resolver import resolve_llm_client
    from src.services.org_settings_service import OrgSettingsService
    from src.services.research_runner import ResearchRunner

    async with get_session_factory()() as s:
        actor = await _system_actor(s, org_id)
        if actor is None:
            return {"status": "no_actor"}
        if not (await OrgSettingsService(s, actor).get_settings()).research_enabled:
            return {"status": "switch_off"}
        sources = await live_sources_for_org(s, org_id)
        llm = await resolve_llm_client(s, actor, "AGT-RESEARCHER")
        try:
            run = await ResearchRunner(s, actor, sources=sources, llm=llm).run(
                subject_id, trigger=trigger, run_id=run_id
            )
        except NotFound as exc:
            if not final:
                raise ResearchRowNotYetVisible(str(exc)) from exc
            log.warning(
                "research.run_missing", org=str(org_id), subject=str(subject_id),
                run=str(run_id) if run_id else None,
            )
            return {"status": "missing"}
        status = run.status
        await s.commit()
    log.info("celery.research_run.done", status=status)
    return {"status": status}


@celery_app.task(name="src.jobs.tasks.research_watch_all_orgs")
def research_watch_all_orgs() -> dict[str, int]:
    return _run(_research_watch_all_orgs())


async def _research_watch_all_orgs() -> dict[str, int]:
    from src.integrations.research_sources import live_sources_for_org
    from src.models.organization import Organization
    from src.models.research import ResearchSubject
    from src.services.llm_resolver import resolve_llm_client
    from src.services.org_settings_service import OrgSettingsService
    from src.services.research_watch_service import ResearchWatchService

    totals = {"orgs": 0, "subjects": 0, "items": 0, "failed": 0, "skipped": 0}
    feed_cache: dict = {}
    async with get_session_factory()() as session:
        org_ids = await active_org_ids(session)
    for org_id in org_ids:
        try:
            async with get_session_factory()() as s:
                actor = await _system_actor(s, org_id)
                if actor is None:
                    continue
                if not (await OrgSettingsService(s, actor).get_settings()).research_enabled:
                    continue
                enabled = set(
                    (await s.execute(
                        select(Organization.enabled_divisions).where(Organization.id == org_id)
                    )).scalar_one_or_none() or ()
                )
                subject_ids = [
                    (sub.id, sub.last_sweep_at)
                    for sub in await ResearchWatchService(s, actor).watchlist()
                    if sub.division in enabled
                ]
            totals["orgs"] += 1
        except Exception as exc:
            log.warning("celery.research_watch.org_failed",
                        org_id=str(org_id), error=str(exc))
            continue
        for subject_id, last_sweep_at in subject_ids:
            async with get_session_factory()() as s:
                try:
                    actor = await _system_actor(s, org_id)
                    subject = await s.get(ResearchSubject, subject_id)
                    if actor is None or subject is None:
                        totals["skipped"] += 1
                        log.warning("celery.research_watch.subject_skipped",
                                    org_id=str(org_id), subject=str(subject_id),
                                    reason="no_actor" if actor is None else "subject_gone")
                        continue
                    sources = await live_sources_for_org(s, org_id)
                    llm = await resolve_llm_client(s, actor, "AGT-RESEARCHER")
                    since = last_sweep_at or datetime.now(UTC) - timedelta(days=2)
                    totals["items"] += await ResearchWatchService(s, actor).sweep_subject(
                        subject, sources=sources, llm=llm, since=since,
                        feed_cache=feed_cache,
                    )
                    await s.commit()
                    totals["subjects"] += 1
                except Exception as exc:
                    await s.rollback()
                    totals["failed"] += 1
                    log.warning("celery.research_watch.subject_failed",
                                org_id=str(org_id), subject=str(subject_id),
                                error=str(exc))
    log.info("celery.research_watch.totals", **totals)
    return totals


@celery_app.task(name="src.jobs.tasks.forecast_drift_watchdog_all_orgs")
def forecast_drift_watchdog_all_orgs() -> dict[str, int]:
    return _run(_forecast_drift_watchdog_all_orgs())


async def _forecast_drift_watchdog_all_orgs() -> dict[str, int]:
    from decimal import Decimal

    from src.models.target_bob_forecast import SalesForecast

    totals = {"drift_detected": 0, "opportunities_scanned": 0, "orgs": 0}
    async with services_session() as session:
        org_ids = await active_org_ids(session)
    for org_id in org_ids:
        async with services_session() as s:
            actor = await _system_actor(s, org_id)
            if actor is None:
                continue
            nsvc = NotificationService(s, actor)
            joined = (await s.execute(
                select(Opportunity, SalesForecast)
                .join(SalesForecast, SalesForecast.opportunity_id == Opportunity.id)
                .where(Opportunity.org_id == org_id)
                .where(SalesForecast.org_id == org_id)
                .where(Opportunity.is_deleted.is_(False))
            )).all()
            for opp, sf in joined:
                totals["opportunities_scanned"] += 1
                if opp.close_outcome and opp.close_outcome.value == "lost":
                    expected = Decimal("0")
                elif opp.close_outcome and opp.close_outcome.value in ("won", "won_provisional"):
                    from src.services.booked_amount import booked_amount
                    expected = booked_amount(opp).amount or Decimal("0")
                elif opp.has_promise and opp.tcv_amount is not None:
                    from src.services import revenue_formulas as rf
                    expected = rf.weighted_pipeline([(opp.tcv_amount, opp.probability_pct)])
                else:
                    expected = Decimal("0")
                if sf.forecast_amount != expected:
                    totals["drift_detected"] += 1
                    await nsvc.enqueue(
                        recipient_user_id=opp.owner_user_id,
                        channel=NotificationChannel.TEAMS,
                        title=f"Forecast drift on {opp.short_id}",
                        body=(
                            f"sales_forecasts row reads {sf.forecast_amount} "
                            f"but recompute says {expected}. The CRM "
                            f"auto-corrected this row; please verify."
                        ),
                        linked_entity_type="opportunities",
                        linked_entity_id=opp.id,
                    )
                    prior_amount = sf.forecast_amount
                    sf.forecast_amount = expected
                    await nsvc.write_audit(
                        action="forecast.drift_corrected",
                        entity_type="sales_forecasts",
                        entity_id=sf.id,
                        context={
                            "opportunity_id": str(opp.id),
                            "prior": str(prior_amount),
                            "corrected": str(expected),
                        },
                    )
            await s.commit()
            totals["orgs"] += 1
    log.info("celery.forecast_drift_watchdog.totals", **totals)
    return totals


@celery_app.task(name="src.jobs.tasks.scan_public_shame")
def scan_public_shame() -> dict[str, int]:
    return _run(_scan_public_shame())


async def _scan_public_shame() -> dict[str, int]:
    cfg = get_settings()
    now = datetime.now(UTC)
    sla_map = {
        OppStage.QUALIFYING: cfg.STALE_STAGE_SLA_DAYS_QUALIFYING,
        OppStage.DEVELOPING: cfg.STALE_STAGE_SLA_DAYS_DEVELOPING,
        OppStage.PROPOSING: cfg.STALE_STAGE_SLA_DAYS_PROPOSING,
        OppStage.CLOSING: cfg.STALE_STAGE_SLA_DAYS_CLOSING,
    }
    totals = {"broadcasts": 0, "orgs": 0, "failed": 0}
    async with get_session_factory()() as session:
        org_ids = await active_org_ids(session)
    for org_id in org_ids:
        async with get_session_factory()() as s:
          try:
            actor = await _system_actor(s, org_id)
            if actor is None:
                continue
            nsvc = NotificationService(s, actor)
            for stage, sla_days in sla_map.items():
                cutoff = now - timedelta(days=sla_days)
                stuck = (await s.execute(
                    select(Opportunity)
                    .where(Opportunity.org_id == org_id)
                    .where(Opportunity.is_deleted.is_(False))
                    .where(Opportunity.close_outcome.is_(None))
                    .where(Opportunity.stage == stage)
                    .where(Opportunity.stage_changed_at < cutoff)
                )).scalars().all()
                for opp in stuck:
                    try:
                        days_stale = (now - opp.stage_changed_at).days
                        await nsvc.public_shame_broadcast(
                            opp.id,
                            days_stale=days_stale,
                        )
                        totals["broadcasts"] += 1
                    except Exception as exc:
                        log.warning(
                            "celery.scan_public_shame.opp_failed",
                            opp=str(opp.id), error=str(exc),
                        )
                        totals["failed"] += 1
            await s.commit()
            totals["orgs"] += 1
          except Exception as exc:
            await s.rollback()
            log.warning("celery.scan_public_shame.org_failed",
                        org_id=str(org_id), error=str(exc))
    log.info("celery.scan_public_shame.totals", **totals)
    return totals


@celery_app.task(name="src.jobs.tasks.retry_pending_teams_channels_all_orgs")
def retry_pending_teams_channels_all_orgs() -> dict[str, int]:
    return _run(_retry_pending_teams_channels_all_orgs())


async def _retry_pending_teams_channels_all_orgs() -> dict[str, int]:
    from src.models.agent_decision import TeamsChannel
    totals = {"retried": 0, "succeeded": 0, "deferred": 0}
    async with get_session_factory()() as session:
        org_ids = await active_org_ids(session)
    for org_id in org_ids:
        async with get_session_factory()() as s:
            actor = await _system_actor(s, org_id)
            if actor is None:
                continue
            pending = (await s.execute(
                select(Opportunity)
                .outerjoin(
                    TeamsChannel,
                    (TeamsChannel.opportunity_id == Opportunity.id)
                    & (TeamsChannel.org_id == org_id),
                )
                .where(Opportunity.org_id == org_id)
                .where(Opportunity.is_deleted.is_(False))
                .where(Opportunity.stage.in_([
                    OppStage.DEVELOPING, OppStage.PROPOSING, OppStage.CLOSING
                ]))
                .where(TeamsChannel.id.is_(None))
            )).scalars().all()
            opp_svc = OpportunityService(s, actor)
            for opp in pending:
                totals["retried"] += 1
                try:
                    await opp_svc._provision_teams_channel(opp)
                    if (await s.execute(
                        select(TeamsChannel.id)
                        .where(TeamsChannel.org_id == org_id)
                        .where(TeamsChannel.opportunity_id == opp.id)
                    )).scalar_one_or_none():
                        totals["succeeded"] += 1
                    else:
                        totals["deferred"] += 1
                except Exception:
                    totals["deferred"] += 1
            await s.commit()
    log.info("celery.retry_pending_teams_channels.totals", **totals)
    return totals


@celery_app.task(name="src.jobs.tasks.dispatch_digests_all_orgs")
def dispatch_digests_all_orgs() -> dict[str, int]:
    return _run(_dispatch_digests_all_orgs())


async def _dispatch_digests_all_orgs() -> dict[str, int]:
    from src.services.digest_service import DigestService

    Session = get_session_factory()
    async with Session() as s:
        now_utc = datetime.now(UTC)
        totals = await DigestService.dispatch_due_subscriptions(s, now_utc=now_utc)
        await s.commit()
    log.info("celery.dispatch_digests.totals", **totals)
    return totals


@celery_app.task(name="src.jobs.tasks.reassess_deal")
def reassess_deal(
    org_id: str, opportunity_id: str, trigger: str = "stage_changed"
) -> dict[str, int]:
    return _run(_reassess_deal(uuid.UUID(org_id), uuid.UUID(opportunity_id), trigger))


async def _reassess_deal(
    org_id: uuid.UUID, opportunity_id: uuid.UUID, trigger: str
) -> dict[str, int]:
    from src.services.deal_coach_service import DealCoachService

    async with get_session_factory()() as s:
        actor = await _system_actor(s, org_id)
        if actor is None:
            return {"no_actor": 1}
        assessment = await DealCoachService(s, actor).assess(
            opportunity_id, trigger=trigger
        )
        await s.commit()
    log.info(
        "celery.reassess_deal.done",
        opportunity_id=str(opportunity_id),
        risk_score=assessment.risk_score,
    )
    return {"assessed": 1, "risk_score": assessment.risk_score}


@celery_app.task(name="src.jobs.tasks.snapshot_revenue_all_orgs")
def snapshot_revenue_all_orgs() -> dict[str, int]:
    return _run(_snapshot_revenue_all_orgs())


async def _snapshot_revenue_all_orgs() -> dict[str, int]:
    from src.services.revenue_controller_service import RevenueControllerService

    totals = {"orgs": 0, "snapshots": 0}
    async with services_session() as session:
        org_ids = await active_org_ids(session)
    for org_id in org_ids:
        async with services_session() as s:
            try:
                actor = await _system_actor(s, org_id)
                if actor is None:
                    continue
                await RevenueControllerService(s, actor).review(trigger="daily_cadence")
                await s.commit()
                totals["orgs"] += 1
                totals["snapshots"] += 1
            except Exception as exc:
                await s.rollback()
                log.warning("celery.snapshot_revenue.org_failed",
                            org_id=str(org_id), error=str(exc))
    log.info("celery.snapshot_revenue.totals", **totals)
    return totals


@celery_app.task(name="src.jobs.tasks.autonomous_ops_nightly_all_orgs")
def autonomous_ops_nightly_all_orgs() -> dict[str, int]:
    return _run(_autonomous_ops_nightly_all_orgs())


async def _autonomous_ops_nightly_all_orgs() -> dict[str, int]:
    from src.services.autonomous_ops_service import AutonomousOpsService

    totals = {"orgs": 0, "escalations": 0}
    async with services_session() as session:
        org_ids = await active_org_ids(session)
    for org_id in org_ids:
        async with services_session() as s:
            actor = await _system_actor(s, org_id)
            if actor is None:
                continue
            try:
                review = await AutonomousOpsService(s, actor).run_cycle(
                    trigger="nightly_cadence"
                )
                await s.commit()
                totals["orgs"] += 1
                totals["escalations"] += len(review.escalations or [])
            except Exception as exc:
                await s.rollback()
                log.warning("celery.autonomous_ops.org_failed",
                            org_id=str(org_id), error=str(exc))
    log.info("celery.autonomous_ops.totals", **totals)
    return totals


@celery_app.task(name="src.jobs.tasks.sweep_pending_transcripts")
def sweep_pending_transcripts() -> dict[str, int]:
    return _run(_sweep_pending_transcripts())


SWEEP_LIMIT_PER_ORG = 200


async def _sweep_pending_transcripts() -> dict[str, int]:
    from src.models.activity_transcript import MeetingTranscript, TranscriptProcessed

    cutoff = datetime.now(UTC) - timedelta(minutes=15)
    totals = {"reenqueued": 0}
    rows: list[tuple] = []
    async with get_session_factory()() as session:
        org_ids = (
            await session.execute(
                select(MeetingTranscript.org_id)
                .where(MeetingTranscript.processed_status == TranscriptProcessed.PENDING)
                .where(MeetingTranscript.created_at < cutoff)
                .distinct()
            )
        ).scalars().all()
        for org_id in org_ids:
            rows.extend(
                (
                    await session.execute(
                        select(MeetingTranscript.org_id, MeetingTranscript.id)
                        .where(MeetingTranscript.org_id == org_id)
                        .where(
                            MeetingTranscript.processed_status
                            == TranscriptProcessed.PENDING
                        )
                        .where(MeetingTranscript.created_at < cutoff)
                        .limit(SWEEP_LIMIT_PER_ORG)
                    )
                ).all()
            )
    for org_id, transcript_id in rows:
        process_transcript.delay(str(org_id), str(transcript_id))
        totals["reenqueued"] += 1
    if totals["reenqueued"]:
        log.info("celery.sweep_pending_transcripts.totals", **totals)
    return totals


@celery_app.task(name="src.jobs.tasks.approval_sla_lifecycle")
def approval_sla_lifecycle() -> dict[str, int]:
    return _run(_approval_sla_lifecycle())


async def _approval_sla_lifecycle() -> dict[str, int]:
    from src.models.approval_request import ApprovalRequest
    from src.services.action_engine import ActionEngine
    from src.services.action_item_service import _redis_client
    from src.services.notification_service import NotificationService

    now = datetime.now(UTC)
    totals = {"escalated": 0, "expired": 0}
    r = _redis_client()
    async with get_session_factory()() as session:
        org_ids = await active_org_ids(session)
    for org_id in org_ids:
        async with get_session_factory()() as s:
          try:
            actor = await _system_actor(s, org_id)
            if actor is None:
                continue
            rows = (
                await s.execute(
                    select(ApprovalRequest)
                    .where(ApprovalRequest.org_id == org_id)
                    .where(ApprovalRequest.status == "pending")
                    .where(ApprovalRequest.sla_due_at < now)
                    .limit(500)
                )
            ).scalars().all()
            nsvc = NotificationService(s, actor)
            for req in rows:
                overdue_by = now - req.sla_due_at
                window = req.sla_due_at - req.requested_at
                if overdue_by >= window:
                    req.status = "expired"
                    await nsvc.write_audit(
                        action="approval.expired",
                        entity_type="approval_requests",
                        entity_id=req.id,
                        context={
                            "request_type": req.request_type,
                            "sla_due_at": req.sla_due_at.isoformat(),
                        },
                    )
                    intent_id = (req.payload or {}).get("intent_id")
                    if intent_id:
                        try:
                            await ActionEngine(s, actor).reject(
                                uuid.UUID(str(intent_id)),
                                reason="approval expired past 2x SLA",
                            )
                        except Exception as exc:
                            log.info(
                                "approval_sla.intent_reject_skipped",
                                intent_id=str(intent_id),
                                reason=str(exc)[:120],
                            )
                    await nsvc.enqueue(
                        recipient_user_id=req.requested_by_user_id,
                        channel=NotificationChannel.IN_APP,
                        title="Approval expired",
                        body=(
                            f"'{req.request_type}' sat undecided past twice its "
                            "SLA and has expired. Resubmit if still needed."
                        ),
                        linked_entity_type="approval_requests",
                        linked_entity_id=req.id,
                    )
                    totals["expired"] += 1
                else:
                    key = f"apr_sla_escalated:{req.id}"
                    if r is not None:
                        try:
                            if not r.set(key, "1", nx=True, ex=14 * 24 * 3600):
                                continue
                        except Exception as exc:
                            log.warning(
                                "approval_sla.dedup_degraded",
                                error=str(exc)[:120],
                            )
                    await nsvc.enqueue(
                        recipient_user_id=req.requested_by_user_id,
                        channel=NotificationChannel.IN_APP,
                        title="Approval past its SLA",
                        body=(
                            f"'{req.request_type}' is overdue for a decision "
                            "(pinned at the top of approvers' Today)."
                        ),
                        linked_entity_type="approval_requests",
                        linked_entity_id=req.id,
                    )
                    totals["escalated"] += 1
            await s.commit()
          except Exception as exc:
            await s.rollback()
            log.warning("celery.approval_sla.org_failed",
                        org_id=str(org_id), error=str(exc))
    if totals["escalated"] or totals["expired"]:
        log.info("celery.approval_sla_lifecycle.totals", **totals)
    return totals


@celery_app.task(name="src.jobs.tasks.sweep_abandoned_document_uploads")
def sweep_abandoned_document_uploads() -> dict[str, int]:
    return _run(_sweep_abandoned_document_uploads())


async def _sweep_abandoned_document_uploads() -> dict[str, int]:
    totals = {"swept": 0, "orgs_scanned": 0}
    async with get_session_factory()() as session:
        org_ids = await active_org_ids(session)
    from src.services.document_service import DocumentService

    for org_id in org_ids:
        async with get_session_factory()() as s:
          try:
            actor = await _system_actor(s, org_id)
            if actor is None:
                continue
            n = await DocumentService(s, actor).sweep_abandoned_uploads()
            await s.commit()
            totals["swept"] += n
            totals["orgs_scanned"] += 1
          except Exception as exc:
            await s.rollback()
            log.warning("celery.sweep_abandoned_documents.org_failed",
                        org_id=str(org_id), error=str(exc))
    if totals["swept"]:
        log.info("celery.sweep_abandoned_document_uploads.totals", **totals)
    return totals


@celery_app.task(name="src.jobs.tasks.tenant_integrity_sweep")
def tenant_integrity_sweep() -> dict[str, int]:
    return _run(_tenant_integrity_sweep())


async def _tenant_integrity_sweep() -> dict[str, int]:
    from src.services.tenant_integrity import sweep

    async with get_session_factory()() as session:
        result = await sweep(session)
    return {
        "checked": result.checked,
        "enforced": result.enforced,
        "violations": len(result.violations),
    }
