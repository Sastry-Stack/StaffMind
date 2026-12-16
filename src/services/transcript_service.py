"""Transcript ingestion + processing — Phase 2b.

Spec: §06.05 transcript-pipeline, §06.16 transcript-knowledge-capture,
      FR-AN-01..06, Iron Rule 5 HITL on tag broadcasts.

V&R § 12.2 — Transcript consent enforcement (fail-closed default):
    "Meeting transcripts are stored only with explicit consent and are
    subject to retention configuration."

`ingest()` is the single entry point for inbound transcripts (webhook +
worker paths). It hard-rejects any payload where `consent_captured` is
False or absent: no row is written to `meeting_transcripts`,
`meeting_transcript_chunks`, or `embeddings`, and a
`transcript.rejected_no_consent` audit_log row is emitted so the
rejection is observable. Only payloads with explicit
`consent_captured == True` reach `create_pending`. Treating a missing
field as a rejection is the deliberate fail-closed default — we will
never store a transcript by accident.

Lifecycle:

    pending → processing → processed   (LLM summary + tags + action items)
                        → failed       (DegradedMode-style; retry path)

Iron Rule 4: every read/write filters self.org_id. Transcripts are NOT
region-scoped (they're scoped by the linked opportunity/account, which
the agent later resolves). The Phase-2b ENTITY_SERVICE_MAP gains
`meeting_transcripts` and `transcript_tags` so the enforce gate covers them.

Iron Rule 5: TranscriptTag rows are written with `approval_status=PENDING`.
Promoting one to APPROVED is the HITL gate that triggers the broadcast
(see HITLBroadcastService).
"""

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

# ── The Scribe as a simple governed workflow (ADR-009) ───────────────────────
#
# The post-meeting pipeline is an explicit, ordered sequence of named steps.
# It is NOT a generic workflow engine — just this one capability made legible
# and governed: idempotent, input-validated, time-bounded on the model-bound
# step, audited at every step,
# and fail-closed onto the FAILED status (never a silent infinite PENDING
# retry). Approval controls are unchanged — commitments land as PENDING HITL
# tags, customer-visible sends keep the engine's permanent L1 floor.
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

#: Wall-clock bound on the model-bound extraction (summary + action items +
#: tags). A hung provider fails the step honestly (→ FAILED + audit), never
#: hangs the worker. Retry of a transient drop is the sweep's job (it
#: re-enqueues stale PENDING; a FAILED row is deliberately NOT re-swept).
_SCRIBE_EXTRACTION_TIMEOUT_S = 120.0



class TranscriptService(TenantScopedService):
    # SCOPE-EXEMPT: transcripts arrive via webhook (system actor) and are
    # processed by Celery as a background job. The actor at processing
    # time is `delivery_pmo_system` (leadership-class — bypasses region
    # filter intentionally so the worker can process every org's queue).
    # User-visible REGION/RP scope on the transcript story lives at the
    # TAG layer (TranscriptTagService), where humans approve tags onto
    # specific opportunities/accounts via the SCOPED service `.get` calls.

    # --- Ingest ----------------------------------------------------------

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
        """V&R § 12.2 — fail-closed consent gate at ingest.

        Returns a structured outcome the caller can hand straight back to
        the webhook provider:

            {accepted: True,  transcript_id: "<uuid>", reason: None}
            {accepted: False, transcript_id: None,     reason: "consent_not_captured"}

        On rejection we do NOT write `meeting_transcripts`,
        `meeting_transcript_chunks`, or `embeddings` rows. We DO write a
        `transcript.rejected_no_consent` audit_log row with
        `{source_provider, external_id, recorded_at}` so the rejection is
        auditable.

        `consent_captured` of `None` is treated identically to `False` —
        that is the fail-closed default. We require explicit `True`.
        """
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
        """Idempotent on meeting_id within tenant — replay-safe.

        V&R § 12.2 — defence in depth: if a caller bypasses `ingest()`
        and arrives here with `consent_captured` not-True we refuse to
        persist. The audit row was already emitted on the `ingest()`
        rejection path; here we just keep create_pending fail-closed in
        case a future caller wires it directly.
        """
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

        # Parse occurred_at flexibly — Graph hands us ISO 8601.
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
            transcript_text="",  # filled by processing step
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

    # --- Manual capture (the human door into the Scribe) -----------------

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
        """Manual meeting capture — the human door into the Scribe pipeline.

        A rep who had a Zoom call, a phone call, or an in-person meeting
        pastes the real notes/transcript here and gets the IDENTICAL AI
        treatment as an autonomous Teams meeting: summary, commitments,
        follow-up draft, Coach reassessment. Dual-path by design — manual on
        top of autonomy — and it needs no external integration: `process()`
        runs on the pasted text directly (stored INLINE), so it works in
        production today on real Claude over real content. No mock.

        Consent: the rep submitting IS the attestation (they were in the
        room). We require an explicit `consent_attested=True` and record it
        as `consent_evidence_ref` so it's auditable — the same fail-closed
        stance as the webhook `ingest()` path (V&R § 12.2).

        Anchoring:
          * `opportunity_id` given → anchor explicitly to that deal, scoped
            through OpportunityService.get (Iron Rule 4 → 404 if unseen),
            via the same `link_meeting_to_deal` engine intent the Scribe
            uses. One governed path, whether the anchor is manual or auto.
          * omitted → the pipeline's auto-anchor (J001) resolves the deal
            from participant emails when exactly one open opp is implied;
            zero/ambiguous ⇒ an audited skip (never a guess).

        The caller (router) enqueues `process_transcript` afterwards, exactly
        like the Teams webhook — processing is async, non-blocking.
        """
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
        # Unique per capture → replay-safe within create_pending's idempotency.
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
        # Store the pasted text INLINE so process() runs on it directly —
        # no provider fetch, no mock. This is what makes manual real.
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
        """Human-chosen explicit anchor for a manually captured meeting.

        Scoped through OpportunityService.get (Iron Rule 4 → 404 if the rep
        can't see the deal), then linked via the same `link_meeting_to_deal`
        engine intent the Scribe uses (auto_for_internal → executes now, so
        the Activity exists before the pipeline runs). Participant emails are
        resolved to contacts for the buying-committee; the deal's primary
        contact (or the first matched participant) becomes the follow-up
        recipient.
        """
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
        """Pulled by the Celery worker — system-only path."""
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

    # --- Process (Celery worker entrypoint) -----------------------------

    def _validate_processable(self, t: MeetingTranscript) -> None:
        """Input validation (step: validate). The transcript must have SOME
        source of text — inline text or an object_key to fetch — before the
        pipeline runs. Fail-closed with a clear Validation, never a silent
        empty run. (Existence + consent are already enforced upstream by
        get()/ingest(); this guards the process contract.)"""
        if not (t.transcript_text or t.object_key):
            raise Validation(
                "transcript has neither inline text nor an object_key to fetch — "
                "nothing to process."
            )

    async def process(self, transcript_id: uuid.UUID) -> dict[str, int]:
        """The Scribe's governed workflow entrypoint.

        Ordered steps (``SCRIBE_STEPS``): validate → anchor → ensure_text →
        extract → embed → persist_pending_tags → post_meeting → notify_owner
        → reassess_coach → complete. Governance: idempotent (a PROCESSED
        transcript short-circuits); input-validated;
        every failure is audited and lands
        on FAILED (never an infinite PENDING retry); commitments and
        customer-visible sends keep their HITL / L1 approval controls; the
        model-bound extraction is time-bounded. Behaviour is unchanged from
        the prior inline pipeline — this only makes the steps + governance
        explicit.
        """
        t = await self.get(transcript_id)
        if t.processed_status == TranscriptProcessed.PROCESSED:
            return {"already_processed": 1}
        try:
            self._validate_processable(t)  # step: validate
            return await self._run_scribe_workflow(t)
        except Exception as exc:  # FAIL-CLOSED — never raise into Celery
            return await self._fail_closed(transcript_id, exc)

    async def _fail_closed(
        self, transcript_id: uuid.UUID, exc: Exception
    ) -> dict[str, int]:
        """Land a transcript on FAILED in a CLEAN transaction after any
        unhandled error. The Scribe must NEVER let an exception escape to the
        Celery task (``_process_transcript``): the task's ``async with
        session`` closes WITHOUT commit on a raise → the row rolls back to
        PENDING → ``sweep_pending_transcripts`` re-enqueues it every 15 minutes
        forever. FAILED is the honest terminal state (the sweep does NOT retry
        it). This backstops the already-handled fetch/extraction degradation
        paths for the REMAINING failure modes — invalid input
        (``_validate_processable``), an LLM-JSON parse bug, a downstream-step
        error — so a single bad transcript can't become an infinite silent
        retry loop."""
        log.warning(
            "scribe.process_failed",
            transcript_id=str(transcript_id),
            error=str(exc)[:300],
            error_type=type(exc).__name__,
        )
        try:
            # Most unhandled failures here — invalid input, an LLM-JSON parse
            # bug, a step logic error — leave the DB transaction perfectly
            # valid, so write FAILED directly. Only a rarer DB-level error
            # (IntegrityError mid-step) poisons the transaction; that raises
            # below and we recover on a clean one.
            await self._write_failed(transcript_id, exc)
        except Exception:
            try:
                # Poisoned transaction — roll back to a healthy state (in prod
                # the transcript row was committed by ingest before the task,
                # so this discards only the half-applied processing work) and
                # land FAILED on a clean transaction.
                await self.session.rollback()
                await self._write_failed(transcript_id, exc)
            except Exception:  # terminal write must never re-raise into Celery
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
        """Step: extract — the three CORE LLM calls (summary, action items,
        knowledge tags). Everything downstream depends on these, so a failure
        here fails the run (the caller lands it on FAILED). Untrusted
        transcript text is fenced (H-7). Returns (summary, action_items, tags)
        responses; time-bounded by the caller's wait_for."""
        from src.integrations.llm import LLMMessage, get_llm_client
        from src.services.prompt_hygiene import UNTRUSTED_CONTENT_RULE, fence_untrusted

        _ = get_llm_client  # provider choice already resolved via `client`
        fenced = fence_untrusted("\n\n".join(chunks)[:25000], source="meeting_transcript")

        # 1. Summary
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
        # 2. Action items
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
        # 3. Knowledge tags (decisions / lessons / mentions / sentiment)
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
        """Execute the ordered Scribe steps. A
        failed step is audited and lands on FAILED (never a silent infinite
        PENDING). All LLM calls go through ``get_llm_client()``."""
        from src.integrations import fireflies, notion
        from src.integrations.llm import get_llm_client

        t.processed_status = TranscriptProcessed.PROCESSING
        await self.session.flush()

        # J001 — anchor the meeting to its deal BEFORE the rest of the
        # pipeline, so summary/follow-up/Coach/notification all have a deal
        # context. Best-effort: a failure here must never block capture.
        try:
            await self._auto_anchor(t)
        except Exception as exc:  # — anchoring never blocks capture
            await self.write_audit(
                action="transcript.auto_anchor_failed",
                entity_type="meeting_transcripts",
                entity_id=t.id,
                context={"error": str(exc)[:500]},
            )
            log.warning("scribe.auto_anchor_failed", error=str(exc))

        # Pull the text from the recording provider if not already inline.
        # A DETERMINISTIC fetch failure (recording deleted → 404, bad key)
        # must land on FAILED like the degraded-LLM path below — the old
        # flow raised, rolled back to PENDING, and the 15-minute sweep
        # re-enqueued it forever.
        if not t.transcript_text and t.object_key:
            try:
                if t.provider == RecordingProvider.FIREFLIES:
                    t.transcript_text = await fireflies.fetch_transcript(t.object_key)
                elif t.provider == RecordingProvider.NOTION:
                    t.transcript_text = await notion.fetch_transcript(t.object_key)
                else:
                    # Teams native / manual upload — assume the URL points at
                    # plain text or VTT we already stored.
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

        # Summary + action items + tags are the CORE extraction — unlike the
        # embed step below (best-effort search augmentation), everything
        # downstream depends on these. Found live: a degraded LLM provider
        # (missing/expired key, outage, rate limit) used to crash this whole
        # Celery task with an unhandled DegradedMode. The transcript stayed
        # PENDING forever, and `sweep_pending_transcripts` re-enqueues any
        # row still PENDING after 15 minutes — so a persistent
        # misconfiguration turned every meeting capture into a silently,
        # infinitely-retried no-op (no summary, no commitments, no
        # follow-up), with the submitting rep seeing nothing wrong (the
        # capture endpoint already returned 202). A degraded provider is an
        # honest failure mode, not a crash: land on the FAILED status (which
        # the sweep does NOT retry) and audit it, matching the Deal Coach /
        # Revenue Controller narrate-with-fallback precedent for the same
        # error class.
        try:
            summary_resp, ai_resp, tags_resp = await asyncio.wait_for(
                self._scribe_extract(client, chunks),
                timeout=_SCRIBE_EXTRACTION_TIMEOUT_S,
            )
        except (DegradedMode, TimeoutError) as exc:
            # A degraded provider OR a hung/slow provider (timeout) is an
            # honest failure, not a crash: land on FAILED (the sweep does NOT
            # retry FAILED) and audit it — never an infinite PENDING retry.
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

        # 4. Embed each chunk (deterministic in mock; real in prod).
        # RA3-L2 closure: embed failures used to be silently swallowed
        # (`except Exception: pass`), which violated IR-8 ("StaffMind never
        # silently fails"). Now: log + write_audit so an embed-quota
        # exhaustion surfaces visibly. Embed remains best-effort
        # because the rest of the transcript pipeline (summary +
        # tags + action items) can land without the vector index;
        # the embedding is a Phase-3 search-augmentation, not a
        # correctness-critical step.

        from src.core.exceptions import DegradedMode as _DegradedMode
        embed_failures = 0
        for chunk in chunks:
            try:
                await client.embed(text=chunk)
                # Phase 2b stores the embedding in pgvector via the
                # existing column on MeetingTranscript (added in 0002).
                # The actual column write happens via raw SQL because
                # SQLAlchemy doesn't expose pgvector as a typed column
                # without an extension wheel. Iron-Rule-4: parameterised.
                # We just verify the call works here; the actual store
                # lands when pgvector wheel is available in the deploy.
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

        # Use the robust extractor (agents/base) — real Claude wraps JSON in
        # ```json fences or a preamble, so a naive `json.loads` gated on
        # startswith("{") silently dropped every summary/commitment/tag
        # (Leadership stress test F1b: the mock returns bare JSON so this only
        # showed up against real Claude). extract_json_object handles fences +
        # brace-substring and returns {} on genuine failure.
        from src.agents.base import extract_json_object

        summary_payload = extract_json_object(summary_resp.content)
        ai_payload = extract_json_object(ai_resp.content)
        tags_payload = extract_json_object(tags_resp.content)

        # Persist tags (HITL: PENDING).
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
                    # entity_type / entity_id resolved at HITL-approve time
                    entity_type="mention",
                    entity_id=t.id,  # placeholder until resolved
                    tag_type=tt,
                    tag_content=str(item.get("tag_content", ""))[:5000],
                    confidence=conf,
                    approval_status=TagApprovalStatus.PENDING,
                )
            )
            tag_count += 1

        # RA3-H1 closure: action items must NOT be persisted to
        # `action_items` directly from the LLM extraction step — that
        # would be an IR-5 violation (state mutation before human
        # approval). Instead, we persist each extracted action item as
        # a `TranscriptTag` of type ACTION_ITEM in PENDING. When the
        # human approves the tag via TranscriptTagService.approve, AGT-06
        # creates the real ActionItem row anchored to the correct
        # opportunity/lead and owner. This keeps the HITL gate where it
        # belongs.
        action_item_count = 0
        for item in (ai_payload.get("items") if isinstance(ai_payload, dict) else []) or []:
            desc = str(item.get("description", "")).strip()
            if not desc:
                continue
            self.session.add(
                TranscriptTag(
                    org_id=self.org_id,
                    transcript_id=t.id,
                    entity_type="mention",  # placeholder; set on approval
                    entity_id=t.id,         # placeholder; set on approval
                    tag_type=TagType.ACTION_ITEM,
                    tag_content=desc[:5000],
                    confidence=0.7,         # extracted by LLM, awaiting HITL
                    approval_status=TagApprovalStatus.PENDING,
                )
            )
            action_item_count += 1

        # ── MISSION-002: the Scribe's post-meeting work ─────────────────
        # Everything below flows through the Action Execution Engine —
        # summary persisted (auto, internal artifact), follow-up drafted
        # (approval-gated: customer-visible L1 floor), owner notified.
        # The Scribe never mutates domain state directly.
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
        except Exception as exc:  # — Scribe extras never block core processing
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

        # MISSION-004: meeting processed → the Deal Coach reassesses the deal
        # (event-driven reasoning; best-effort — coaching never blocks capture).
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

    # ── MISSION-002 Scribe helpers ───────────────────────────────────────

    # ── J001: zero-input deal anchoring ─────────────────────────────────

    def _participant_emails(self, t: MeetingTranscript) -> set[str]:
        """Lower-cased participant emails from the stored meeting payload.
        Tolerant of shapes: {'raw': [...]} or a bare list; each item may
        carry 'email', a Graph-style nested 'emailAddress.address', or a
        UPN."""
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
        """Anchor a meeting to its deal automatically so the seller never
        updates StaffMind after a meeting (J001). Participant emails → org
        contacts → open opportunities on those accounts. Anchors ONLY when
        exactly one open opp is implied; zero or ambiguous ⇒ an AUDITED
        skip — the human HITL tag-resolution path disambiguates, the Scribe
        never guesses. A pre-existing Activity link (human-entered or a
        prior run) is left untouched.

        The mutation itself goes through the Action Execution Engine
        (link_meeting_to_deal, auto for an internal artifact) — the Scribe
        never writes domain state directly.
        """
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
            return  # respect human-entered / prior link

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
                "Scribe matched a meeting participant to a StaffMind contact whose "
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
        """The transcript's deal context comes via the Activity that references
        it. No activity link → no deal context → the Scribe honestly skips
        deal-scoped work (no guessing)."""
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
            # J001 — fall back to the meeting's own contact when the deal has
            # no primary set. The whole point of zero-input selling is that
            # the seller hasn't hand-curated the deal; the person in the room
            # is the right recipient for the follow-up.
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
        """Draft the customer follow-up, record the AgentDecision (v2 stamps),
        and submit the send intent — which ALWAYS routes to approval
        (customer-visible L1 floor). Returns True when a draft reached the
        approval queue."""
        import hashlib

        from src.agents.skill_follow_up import PROMPT_VERSION, draft_follow_up_email
        from src.models.agent_decision import AgentDecision, HitlStatus

        prompt_version = PROMPT_VERSION
        our_items = [
            i
            for i in (ai_payload.get("items") or [])
            if str(i.get("owner_role", "")).lower() in ("us", "pinacca", "internal")
        ]
        # Sign with the deal owner's real name — never "[Your Name]".
        sender_name = None
        if deal_ctx.get("owner_user_id"):
            from src.models.user import User

            owner = await self.session.get(User, deal_ctx["owner_user_id"])
            if owner is not None:
                sender_name = f"{owner.first_name} {owner.last_name}".strip() or None

        # Shared skill — same drafting brain as Ask StaffMind (MISSION-003).
        drafted, draft_resp = await draft_follow_up_email(
            client,
            summary=summary_payload,
            commitments=our_items,
            opportunity_name=deal_ctx["opportunity_name"],
            sender_name=sender_name,
        )
        if drafted is None:
            return False  # honest: no valid draft, nothing queued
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

        # A newer meeting's draft retires the older pending one — never two
        # near-identical customer emails approvable side by side (audited).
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
        except Exception as exc:  # — notification failure never blocks processing
            log.warning("scribe.notify_owner_failed", error=str(exc))


def _chunk(text: str, *, max_chars: int) -> list[str]:
    """Split on paragraph boundaries (\n\n) when possible, else hard cuts.
    Plain-python; deterministic; testable."""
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
    # Hard-split any chunk that's still too big.
    final: list[str] = []
    for c in chunks:
        if len(c) <= max_chars:
            final.append(c)
        else:
            for i in range(0, len(c), max_chars):
                final.append(c[i:i + max_chars])
    return final
