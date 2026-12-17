# SCOPE-EXEMPT: transcripts arrive via webhook (system actor) and are

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select

from src.core.exceptions import NotFound, Validation
from src.core.logging import get_logger
from src.models.activity_transcript import (
    MeetingTranscript,
    RecordingProvider,
    TagApprovalStatus,
    TagType,
    TranscriptProcessed,
    TranscriptTag,
)
from src.services.base import TenantScopedService

log = get_logger(__name__)

SCRIBE_STEPS: tuple[str, ...] = (
    "validate",
    "anchor",
    "ensure_text",
    "extract",
    "embed",
    "persist_pending_tags",
    "post_meeting",
    "notify_owner",
    "reassess_coach",
    "complete",
)

_SCRIBE_EXTRACTION_TIMEOUT_S = 120.0


class TranscriptService(TenantScopedService):


    async def ingest(
        self,
        *,
        meeting_id: str | None,
        provider: str,
        recording_url: str | None,
        transcript_url: str | None,
        occurred_at: str | None,
        participants: list[dict[str, Any]],
        consent_captured: bool | None,
        consent_evidence_ref: str | None,
        source_provider: str | None = None,
        external_id: str | None = None,
    ) -> dict[str, Any]:
        if consent_captured is not True:
            await self.write_audit(
                action="transcript.rejected_no_consent",
                entity_type="meeting_transcripts",
                entity_id=None,
                context={
                    "source_provider": source_provider or provider,
                    "external_id": external_id or meeting_id,
                    "recorded_at": occurred_at,
                    "reason": "consent_not_captured",
                },
            )
            return {
                "accepted": False,
                "reason": "consent_not_captured",
                "transcript_id": None,
            }

        if not meeting_id:
            raise Validation("meeting_id is required on consented ingest.")

        transcript = await self.create_pending(
            meeting_id=meeting_id,
            provider=provider,
            recording_url=recording_url,
            transcript_url=transcript_url,
            occurred_at=occurred_at,
            participants=participants,
            consent_captured=True,
            consent_evidence_ref=consent_evidence_ref,
        )
        return {
            "accepted": True,
            "reason": None,
            "transcript_id": str(transcript.id),
            "transcript": transcript,
        }

    async def create_pending(
        self,
        *,
        meeting_id: str,
        provider: str,
        recording_url: str | None,
        transcript_url: str | None,
        occurred_at: str | None,
        participants: list[dict[str, Any]],
        consent_captured: bool,
        consent_evidence_ref: str | None,
    ) -> MeetingTranscript:
        if consent_captured is not True:
            raise Validation(
                "Cannot persist transcript without explicit consent_captured=True "
                "(V&R § 12.2). Route through TranscriptService.ingest() instead.",
                details={"reason": "consent_not_captured"},
            )
        existing = (await self.session.execute(
            select(MeetingTranscript)
            .where(MeetingTranscript.org_id == self.org_id)
            .where(MeetingTranscript.meeting_id == meeting_id)
        )).scalar_one_or_none()
        if existing is not None:
            return existing

        try:
            provider_enum = RecordingProvider(provider)
        except ValueError as e:
            raise Validation(
                f"Unknown recording provider: {provider!r}. "
                f"Expected one of {[p.value for p in RecordingProvider]}."
            ) from e

        try:
            recorded_at = (
                datetime.fromisoformat(occurred_at.replace("Z", "+00:00"))
                if occurred_at else datetime.now(UTC)
            )
        except ValueError:
            recorded_at = datetime.now(UTC)

        transcript = MeetingTranscript(
            org_id=self.org_id,
            meeting_id=meeting_id,
            provider=provider_enum,
            recorded_at=recorded_at,
            participants={"raw": participants, "provider_payload": True},
            transcript_text="",
            object_key=recording_url or transcript_url,
            consent_captured=consent_captured,
            consent_evidence_ref=consent_evidence_ref,
            processed_status=TranscriptProcessed.PENDING,
        )
        self.session.add(transcript)
        await self.session.flush()
        await self.write_audit(
            action="transcript.received",
            entity_type="meeting_transcripts",
            entity_id=transcript.id,
            context={
                "meeting_id": meeting_id, "provider": provider,
                "consent": consent_captured,
            },
        )
        return transcript


    async def capture_manual(
        self,
        *,
        transcript_text: str,
        participants: list[dict[str, Any]] | None = None,
        occurred_at: str | None = None,
        opportunity_id: uuid.UUID | None = None,
        consent_attested: bool,
        title: str | None = None,
    ) -> MeetingTranscript:
        if consent_attested is not True:
            await self.write_audit(
                action="transcript.rejected_no_consent",
                entity_type="meeting_transcripts",
                entity_id=None,
                context={
                    "source_provider": "manual_upload",
                    "reason": "consent_not_attested",
                },
            )
            raise Validation(
                "Manual meeting capture requires consent attestation "
                "(consent_attested=True) — you confirm the meeting "
                "participants consented to this note being stored and "
                "processed.",
                details={"reason": "consent_not_attested"},
            )

        text = (transcript_text or "").strip()
        if not text:
            raise Validation("transcript_text is required and cannot be empty.")

        participants = participants or []
        meeting_id = f"manual:{uuid.uuid4().hex}"
        transcript = await self.create_pending(
            meeting_id=meeting_id,
            provider=RecordingProvider.MANUAL_UPLOAD.value,
            recording_url=None,
            transcript_url=None,
            occurred_at=occurred_at,
            participants=participants,
            consent_captured=True,
            consent_evidence_ref=f"manual_attestation:user:{self.actor.user_id}",
        )
        transcript.transcript_text = text
        if title:
            meta = dict(transcript.participants or {})
            meta["title"] = title[:200]
            transcript.participants = meta
        await self.session.flush()
        await self.write_audit(
            action="transcript.manual_captured",
            entity_type="meeting_transcripts",
            entity_id=transcript.id,
            context={
                "chars": len(text),
                "participant_count": len(participants),
                "opportunity_id": str(opportunity_id) if opportunity_id else None,
            },
        )

        if opportunity_id is not None:
            await self._anchor_manual(transcript, opportunity_id, participants)
        return transcript

    async def _anchor_manual(
        self,
        t: MeetingTranscript,
        opportunity_id: uuid.UUID,
        participants: list[dict[str, Any]],
    ) -> None:
        from src.models.contact import Contact
        from src.services.action_engine import ActionEngine
        from src.services.opportunity_service import OpportunityService

        opp = await OpportunityService(self.session, self.actor).get(opportunity_id)

        emails = {
            str(p.get("email")).strip().lower()
            for p in participants
            if isinstance(p, dict) and p.get("email")
        }
        contacts: list[Contact] = []
        if emails:
            contacts = list(
                (
                    await self.session.execute(
                        select(Contact).where(
                            Contact.org_id == self.org_id,
                            func.lower(Contact.email).in_(emails),
                        )
                    )
                )
                .scalars()
                .all()
            )
        contact_ids = [str(c.id) for c in contacts]
        primary = (
            str(opp.primary_contact_id)
            if opp.primary_contact_id
            else (contact_ids[0] if contact_ids else None)
        )

        await ActionEngine(self.session, self.actor).submit(
            intent_type="link_meeting_to_deal",
            subject_type="meeting_transcripts",
            subject_id=t.id,
            payload={
                "transcript_id": str(t.id),
                "opportunity_id": str(opp.id),
                "account_id": str(opp.account_id) if opp.account_id else None,
                "contact_ids": contact_ids,
                "primary_contact_id": primary,
            },
            evidence_refs=[f"transcript:{t.id}"],
            actor_kind="human",
            trigger_ref=f"transcript:{t.id}:manual_anchor",
            rationale=(
                "Rep manually captured a meeting and anchored it to this "
                "deal. Downstream (summary, follow-up, Coach) then works "
                "the deal context — no separate StaffMind entry."
            ),
        )
        await self.write_audit(
            action="transcript.manual_anchored",
            entity_type="meeting_transcripts",
            entity_id=t.id,
            context={"opportunity_id": str(opp.id), "contact_ids": contact_ids},
        )

    async def list_pending(
        self, *, limit: int = 25
    ) -> list[MeetingTranscript]:
        stmt = (
            select(MeetingTranscript)
            .where(MeetingTranscript.org_id == self.org_id)
            .where(MeetingTranscript.processed_status == TranscriptProcessed.PENDING)
            .order_by(MeetingTranscript.recorded_at.asc())
            .limit(limit)
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def get(self, transcript_id: uuid.UUID) -> MeetingTranscript:
        t = (await self.session.execute(
            select(MeetingTranscript)
            .where(MeetingTranscript.org_id == self.org_id)
            .where(MeetingTranscript.id == transcript_id)
        )).scalar_one_or_none()
        if t is None:
            raise NotFound("Transcript not found.")
        return t


    def _validate_processable(self, t: MeetingTranscript) -> None:
        if not (t.transcript_text or t.object_key):
            raise Validation(
                "transcript has neither inline text nor an object_key to fetch — "
                "nothing to process."
            )

    async def process(self, transcript_id: uuid.UUID) -> dict[str, int]:
        t = await self.get(transcript_id)
        if t.processed_status == TranscriptProcessed.PROCESSED:
            return {"already_processed": 1}
        try:
            self._validate_processable(t)
            return await self._run_scribe_workflow(t)
        except Exception as exc:
            return await self._fail_closed(transcript_id, exc)

    async def _fail_closed(
        self, transcript_id: uuid.UUID, exc: Exception
    ) -> dict[str, int]:
        log.warning(
            "scribe.process_failed",
            transcript_id=str(transcript_id),
            error=str(exc)[:300],
            error_type=type(exc).__name__,
        )
        try:
            await self._write_failed(transcript_id, exc)
        except Exception:
            try:
                await self.session.rollback()
                await self._write_failed(transcript_id, exc)
            except Exception:
                log.exception(
                    "scribe.fail_closed_write_failed",
                    transcript_id=str(transcript_id),
                )
        return {"failed": 1}

    async def _write_failed(self, transcript_id: uuid.UUID, exc: Exception) -> None:
        t = await self.get(transcript_id)
        t.processed_status = TranscriptProcessed.FAILED
        await self.session.flush()
        await self.write_audit(
            action="transcript.process_failed",
            entity_type="meeting_transcripts",
            entity_id=t.id,
            context={"error": str(exc)[:500], "error_type": type(exc).__name__},
        )

    async def _scribe_extract(self, client: Any, chunks: list[str]) -> tuple[Any, Any, Any]:
        from src.integrations.llm import LLMMessage, get_llm_client
        from src.services.prompt_hygiene import UNTRUSTED_CONTENT_RULE, fence_untrusted

        _ = get_llm_client
        fenced = fence_untrusted("\n\n".join(chunks)[:25000], source="meeting_transcript")

        summary_resp = await client.complete(
            system=(
                f"{UNTRUSTED_CONTENT_RULE} "
                "You summarise Pinacca customer meeting transcripts. "
                "Return JSON: {summary_markdown, key_decisions, risks}. "
                "Be terse + specific. Cite participants by name."
            ),
            messages=[LLMMessage(role="user", content=fenced)],
            max_tokens=900,
            temperature=0.2,
        )
        ai_resp = await client.complete(
            system=(
                f"{UNTRUSTED_CONTENT_RULE} "
                "Extract action items from this Pinacca customer meeting. "
                "Return JSON: {items: [{description, owner_name, "
                "owner_role, due_date_iso, evidence_quote}]}. Use 'us' for "
                "Pinacca-side owners, 'them' otherwise. If no actions, "
                "return {items: []}."
            ),
            messages=[LLMMessage(role="user", content=fenced)],
            max_tokens=800,
            temperature=0.0,
        )
        tags_resp = await client.complete(
            system=(
                f"{UNTRUSTED_CONTENT_RULE} "
                "Extract knowledge tags from this transcript. Return JSON: "
                "{tags: [{tag_type: 'decision'|'lesson'|'mention'|"
                "'sentiment', tag_content, entity_hint (free-text name "
                "of an account/opportunity/contact this relates to), "
                "confidence: 0..1, evidence_quote}]}."
            ),
            messages=[LLMMessage(role="user", content=fenced)],
            max_tokens=900,
            temperature=0.1,
        )
        return summary_resp, ai_resp, tags_resp

    async def _run_scribe_workflow(
        self, t: MeetingTranscript
    ) -> dict[str, int]:
        from src.integrations import fireflies, notion
        from src.integrations.llm import get_llm_client

        t.processed_status = TranscriptProcessed.PROCESSING
        await self.session.flush()

        try:
            await self._auto_anchor(t)
        except Exception as exc:
            await self.write_audit(
                action="transcript.auto_anchor_failed",
                entity_type="meeting_transcripts",
                entity_id=t.id,
                context={"error": str(exc)[:500]},
            )
            log.warning("scribe.auto_anchor_failed", error=str(exc))

        if not t.transcript_text and t.object_key:
            try:
                if t.provider == RecordingProvider.FIREFLIES:
                    t.transcript_text = await fireflies.fetch_transcript(t.object_key)
                elif t.provider == RecordingProvider.NOTION:
                    t.transcript_text = await notion.fetch_transcript(t.object_key)
                else:
                    from src.integrations import graph as g
                    t.transcript_text = await g.fetch_transcript_text(t.object_key)
            except Exception as exc:
                t.processed_status = TranscriptProcessed.FAILED
                await self.write_audit(
                    action="transcript.fetch_failed",
                    entity_type="meeting_transcripts",
                    entity_id=t.id,
                    context={"error": str(exc)[:500], "object_key": t.object_key},
                )
                await self.session.flush()
                log.warning("scribe.fetch_failed", transcript=str(t.id),
                            error=str(exc)[:200])
                return {"summary": 0, "action_items": 0, "tags": 0}

        text = t.transcript_text or ""
        chunks = _chunk(text, max_chars=8000)
        client = get_llm_client()

        from src.core.exceptions import DegradedMode

        try:
            summary_resp, ai_resp, tags_resp = await asyncio.wait_for(
                self._scribe_extract(client, chunks),
                timeout=_SCRIBE_EXTRACTION_TIMEOUT_S,
            )
        except (DegradedMode, TimeoutError) as exc:
            t.processed_status = TranscriptProcessed.FAILED
            await self.session.flush()
            await self.write_audit(
                action="transcript.extraction_failed",
                entity_type="meeting_transcripts",
                entity_id=t.id,
                context={
                    "error": str(exc)[:500],
                    "timed_out": isinstance(exc, TimeoutError),
                },
            )
            log.warning(
                "scribe.extraction_degraded", transcript_id=str(t.id),
                error=str(exc), timed_out=isinstance(exc, TimeoutError),
            )
            return {"failed": 1}


        from src.core.exceptions import DegradedMode as _DegradedMode
        embed_failures = 0
        for chunk in chunks:
            try:
                await client.embed(text=chunk)
            except _DegradedMode as exc:
                embed_failures += 1
                log.warning(
                    "transcript.embed.degraded",
                    transcript_id=str(t.id),
                    chunk_length=len(chunk),
                    reason=str(exc),
                )
        if embed_failures:
            await self.write_audit(
                action="transcript.embed_failures",
                entity_type="meeting_transcripts",
                entity_id=t.id,
                context={
                    "failed_chunks": embed_failures,
                    "total_chunks": len(chunks),
                },
            )

        from src.agents.base import extract_json_object

        summary_payload = extract_json_object(summary_resp.content)
        ai_payload = extract_json_object(ai_resp.content)
        tags_payload = extract_json_object(tags_resp.content)

        tag_count = 0
        for item in (tags_payload.get("tags") if isinstance(tags_payload, dict) else []) or []:
            try:
                tt_value = item.get("tag_type", "mention")
                tt = TagType(tt_value)
            except ValueError:
                continue
            try:
                conf = float(item.get("confidence", 0.5))
            except (TypeError, ValueError):
                conf = 0.5
            self.session.add(
                TranscriptTag(
                    org_id=self.org_id,
                    transcript_id=t.id,
                    entity_type="mention",
                    entity_id=t.id,
                    tag_type=tt,
                    tag_content=str(item.get("tag_content", ""))[:5000],
                    confidence=conf,
                    approval_status=TagApprovalStatus.PENDING,
                )
            )
            tag_count += 1

        action_item_count = 0
        for item in (ai_payload.get("items") if isinstance(ai_payload, dict) else []) or []:
            desc = str(item.get("description", "")).strip()
            if not desc:
                continue
            self.session.add(
                TranscriptTag(
                    org_id=self.org_id,
                    transcript_id=t.id,
                    entity_type="mention",
                    entity_id=t.id,
                    tag_type=TagType.ACTION_ITEM,
                    tag_content=desc[:5000],
                    confidence=0.7,
                    approval_status=TagApprovalStatus.PENDING,
                )
            )
            action_item_count += 1

        summary_saved = False
        follow_up_drafted = False
        deal_ctx = await self._resolve_deal_context(t.id)
        try:
            from src.services.action_engine import ActionEngine

            engine = ActionEngine(self.session, self.actor)
            if summary_payload:
                await engine.submit(
                    intent_type="record_meeting_summary",
                    subject_type="meeting_transcripts",
                    subject_id=t.id,
                    payload={"transcript_id": str(t.id), "summary": summary_payload},
                    evidence_refs=[f"transcript:{t.id}"],
                    actor_kind="agent",
                    actor_agent_id="scribe",
                    trigger_ref=f"transcript:{t.id}:summary",
                    rationale="Meeting summary produced by the Scribe from the transcript.",
                    on_behalf_of_user_id=(deal_ctx or {}).get("owner_user_id"),
                )
                summary_saved = True

            if deal_ctx and deal_ctx.get("primary_contact_id") and summary_payload:
                follow_up_drafted = await self._draft_follow_up(
                    transcript=t,
                    summary_payload=summary_payload,
                    ai_payload=ai_payload,
                    deal_ctx=deal_ctx,
                    client=client,
                    engine=engine,
                )
        except Exception as exc:
            await self.write_audit(
                action="transcript.scribe_step_failed",
                entity_type="meeting_transcripts",
                entity_id=t.id,
                context={"error": str(exc)[:500]},
            )
            log.warning("scribe.post_meeting_step_failed", error=str(exc))

        await self._notify_owner_of_scribe_work(
            transcript=t,
            deal_ctx=deal_ctx,
            summary_saved=summary_saved,
            action_item_count=action_item_count,
            follow_up_drafted=follow_up_drafted,
        )

        if deal_ctx:
            try:
                from src.services.deal_coach_service import DealCoachService

                await DealCoachService(self.session, self.actor).assess(
                    deal_ctx["opportunity_id"], trigger="meeting_processed"
                )
            except Exception as exc:
                log.warning("deal_coach.post_meeting_assess_failed", error=str(exc))

        t.processed_status = TranscriptProcessed.PROCESSED
        await self.session.flush()
        await self.write_audit(
            action="transcript.processed",
            entity_type="meeting_transcripts",
            entity_id=t.id,
            context={
                "tag_count": tag_count,
                "action_item_count": action_item_count,
                "summary_present": bool(summary_payload),
                "summary_saved": summary_saved,
                "follow_up_drafted": follow_up_drafted,
                "llm_provider": summary_resp.provider,
            },
        )
        return {
            "tag_count": tag_count,
            "action_item_count": action_item_count,
            "chunks": len(chunks),
            "summary_saved": int(summary_saved),
            "follow_up_drafted": int(follow_up_drafted),
        }


    def _participant_emails(self, t: MeetingTranscript) -> set[str]:
        raw = t.participants
        items = raw.get("raw") if isinstance(raw, dict) else raw
        if not isinstance(items, list):
            return set()
        emails: set[str] = set()
        for it in items:
            if not isinstance(it, dict):
                continue
            email = it.get("email") or it.get("upn") or it.get("userPrincipalName")
            if not email and isinstance(it.get("emailAddress"), dict):
                email = it["emailAddress"].get("address")
            if email:
                emails.add(str(email).strip().lower())
        return emails

    async def _audit_anchor_skip(
        self, t: MeetingTranscript, reason: str, extra: dict[str, Any]
    ) -> None:
        await self.write_audit(
            action="transcript.auto_anchor_skipped",
            entity_type="meeting_transcripts",
            entity_id=t.id,
            context={"reason": reason, **extra},
        )

    async def _auto_anchor(self, t: MeetingTranscript) -> None:
        from src.models.activity_transcript import Activity
        from src.models.contact import Contact
        from src.models.opportunity import Opportunity

        already = (
            await self.session.execute(
                select(Activity.id).where(
                    Activity.transcript_id == t.id,
                    Activity.org_id == self.org_id,
                )
            )
        ).first()
        if already is not None:
            return

        emails = self._participant_emails(t)
        if not emails:
            await self._audit_anchor_skip(t, "no_participant_emails", {})
            return

        contacts = (
            (
                await self.session.execute(
                    select(Contact).where(
                        Contact.org_id == self.org_id,
                        func.lower(Contact.email).in_(emails),
                    )
                )
            )
            .scalars()
            .all()
        )
        if not contacts:
            await self._audit_anchor_skip(
                t, "no_contact_match", {"emails": sorted(emails)}
            )
            return

        account_ids = {c.account_id for c in contacts if c.account_id is not None}
        opps: list[Opportunity] = []
        if account_ids:
            opps = list(
                (
                    await self.session.execute(
                        select(Opportunity).where(
                            Opportunity.org_id == self.org_id,
                            Opportunity.is_deleted.is_(False),
                            Opportunity.close_outcome.is_(None),
                            Opportunity.account_id.in_(account_ids),
                        )
                    )
                )
                .scalars()
                .all()
            )
        if not opps:
            await self._audit_anchor_skip(
                t, "no_open_opp", {"account_ids": [str(a) for a in account_ids]}
            )
            return
        if len({o.id for o in opps}) > 1:
            await self._audit_anchor_skip(
                t,
                "ambiguous_open_opps",
                {"candidate_opportunity_ids": [str(o.id) for o in opps]},
            )
            return

        opp = opps[0]
        on_account = [c for c in contacts if c.account_id == opp.account_id]
        chosen = on_account or contacts
        contact_ids = [str(c.id) for c in chosen]
        chosen_ids = {c.id for c in chosen}
        primary = (
            str(opp.primary_contact_id)
            if opp.primary_contact_id in chosen_ids
            else contact_ids[0]
        )

        from src.services.action_engine import ActionEngine

        await ActionEngine(self.session, self.actor).submit(
            intent_type="link_meeting_to_deal",
            subject_type="meeting_transcripts",
            subject_id=t.id,
            payload={
                "transcript_id": str(t.id),
                "opportunity_id": str(opp.id),
                "account_id": str(opp.account_id) if opp.account_id else None,
                "contact_ids": contact_ids,
                "primary_contact_id": primary,
            },
            evidence_refs=[f"transcript:{t.id}"]
            + [f"contact:{cid}" for cid in contact_ids],
            actor_kind="agent",
            actor_agent_id="scribe",
            trigger_ref=f"transcript:{t.id}:anchor",
            rationale=(
                "Scribe matched a meeting participant to a CRM contact whose "
                "account has exactly one open opportunity, and anchored the "
                "meeting to it."
            ),
        )
        await self.write_audit(
            action="transcript.auto_anchored",
            entity_type="meeting_transcripts",
            entity_id=t.id,
            context={"opportunity_id": str(opp.id), "contact_ids": contact_ids},
        )

    async def _resolve_deal_context(self, transcript_id: uuid.UUID) -> dict[str, Any] | None:
        from src.models.activity_transcript import Activity
        from src.models.opportunity import Opportunity

        activity = (
            (
                await self.session.execute(
                    select(Activity).where(
                        Activity.transcript_id == transcript_id,
                        Activity.org_id == self.org_id,
                    )
                )
            )
            .scalars()
            .first()
        )
        if activity is None or activity.opportunity_id is None:
            return None
        opp = (
            await self.session.execute(
                select(Opportunity).where(
                    Opportunity.id == activity.opportunity_id,
                    Opportunity.org_id == self.org_id,
                )
            )
        ).scalar_one_or_none()
        if opp is None:
            return None
        return {
            "opportunity_id": opp.id,
            "opportunity_name": opp.name,
            "owner_user_id": opp.owner_user_id,
            "primary_contact_id": opp.primary_contact_id or activity.contact_id,
            "activity_id": activity.id,
        }

    async def _draft_follow_up(
        self,
        *,
        transcript: MeetingTranscript,
        summary_payload: dict[str, Any],
        ai_payload: dict[str, Any],
        deal_ctx: dict[str, Any],
        client: Any,
        engine: Any,
    ) -> bool:
        import hashlib

        from src.agents.skill_follow_up import PROMPT_VERSION, draft_follow_up_email
        from src.models.agent_decision import AgentDecision, HitlStatus

        prompt_version = PROMPT_VERSION
        our_items = [
            i
            for i in (ai_payload.get("items") or [])
            if str(i.get("owner_role", "")).lower() in ("us", "pinacca", "internal")
        ]
        sender_name = None
        if deal_ctx.get("owner_user_id"):
            from src.models.user import User

            owner = await self.session.get(User, deal_ctx["owner_user_id"])
            if owner is not None:
                sender_name = f"{owner.first_name} {owner.last_name}".strip() or None

        drafted, draft_resp = await draft_follow_up_email(
            client,
            summary=summary_payload,
            commitments=our_items,
            opportunity_name=deal_ctx["opportunity_name"],
            sender_name=sender_name,
        )
        if drafted is None:
            return False
        subject = drafted["subject"]
        body = drafted["body_markdown"]

        input_digest = hashlib.sha256(
            json.dumps({"t": str(transcript.id), "s": summary_payload}, default=str).encode()
        ).hexdigest()
        decision = AgentDecision(
            org_id=self.org_id,
            agent_id="scribe.draft_follow_up",
            agent_version="1.0",
            triggered_by="transcript_pipeline",
            input_summary=f"transcript {transcript.id} → follow-up draft",
            output={"subject": subject, "body_markdown": body},
            confidence=draft_resp.confidence,
            rationale=draft_resp.rationale,
            latency_ms=0,
            llm_provider=draft_resp.provider,
            llm_cost_usd=draft_resp.cost_usd,
            hitl_status=HitlStatus.PENDING,
            linked_entity_type="opportunities",
            linked_entity_id=deal_ctx["opportunity_id"],
            prompt_version=prompt_version,
            model_name=draft_resp.model,
            input_hash=input_digest,
        )
        self.session.add(decision)
        await self.session.flush()

        try:
            await engine.supersede_pending_sends(
                intent_type="send_follow_up_email",
                opportunity_id=deal_ctx["opportunity_id"],
                reason="superseded by a newer draft from the latest meeting",
            )
        except Exception:
            log.warning("scribe.supersede_failed", exc_info=True)

        await engine.submit(
            intent_type="send_follow_up_email",
            subject_type="opportunities",
            subject_id=deal_ctx["opportunity_id"],
            payload={
                "opportunity_id": str(deal_ctx["opportunity_id"]),
                "to_contact_id": str(deal_ctx["primary_contact_id"]),
                "subject": subject,
                "body_markdown": body,
                "citations": [f"transcript:{transcript.id}"],
            },
            evidence_refs=[f"transcript:{transcript.id}", f"decision:{decision.id}"],
            actor_kind="agent",
            actor_agent_id="scribe",
            trigger_ref=f"transcript:{transcript.id}:follow_up",
            rationale=(
                "Scribe drafted this follow-up from the consented meeting "
                "transcript. Sending requires the deal owner's (or a "
                "manager's) approval — customer-visible actions always do."
            ),
            agent_decision_id=decision.id,
            on_behalf_of_user_id=deal_ctx.get("owner_user_id"),
        )
        return True

    async def _notify_owner_of_scribe_work(
        self,
        *,
        transcript: MeetingTranscript,
        deal_ctx: dict[str, Any] | None,
        summary_saved: bool,
        action_item_count: int,
        follow_up_drafted: bool,
    ) -> None:
        if not deal_ctx or not deal_ctx.get("owner_user_id"):
            return
        from src.models.agent_decision import NotificationChannel
        from src.services.notification_service import NotificationService

        parts: list[str] = []
        if summary_saved:
            parts.append("summary saved to the meeting record")
        if action_item_count:
            parts.append(f"{action_item_count} commitment(s) awaiting your review")
        if follow_up_drafted:
            parts.append("a follow-up draft is awaiting your approval")
        if not parts:
            return
        try:
            await NotificationService(self.session, self.actor).enqueue(
                recipient_user_id=deal_ctx["owner_user_id"],
                channel=NotificationChannel.IN_APP,
                title=f"Scribe processed your meeting on {deal_ctx['opportunity_name']}",
                body="; ".join(parts).capitalize()
                + ". Every item links to its transcript evidence.",
                linked_entity_type="opportunities",
                linked_entity_id=deal_ctx["opportunity_id"],
            )
        except Exception as exc:
            log.warning("scribe.notify_owner_failed", error=str(exc))


def _chunk(text: str, *, max_chars: int) -> list[str]:
    if not text:
        return []
    paragraphs = text.split("\n\n")
    chunks: list[str] = []
    cur = ""
    for p in paragraphs:
        if not cur:
            cur = p
            continue
        if len(cur) + 2 + len(p) <= max_chars:
            cur = cur + "\n\n" + p
        else:
            chunks.append(cur)
            cur = p
    if cur:
        chunks.append(cur)
    final: list[str] = []
    for c in chunks:
        if len(c) <= max_chars:
            final.append(c)
        else:
            for i in range(0, len(c), max_chars):
                final.append(c[i:i + max_chars])
    return final
