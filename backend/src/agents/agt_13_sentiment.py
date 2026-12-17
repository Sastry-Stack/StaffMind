
from __future__ import annotations

import uuid
from typing import Any

from src.agents.base import AgentBase, extract_json_object
from src.integrations.llm.base import LLMMessage, LLMResponse


async def per_stakeholder_rollup(session, actor, *, opportunity_id) -> dict:
    import json

    from sqlalchemy import select

    from src.models.activity_transcript import (
        TagApprovalStatus,
        TagType,
        TranscriptTag,
    )
    from src.models.contact import Contact
    from src.services.activity_service import ActivityService

    act_svc = ActivityService(session, actor)
    activities, _ = await act_svc.list(
        opportunity_id=opportunity_id, limit=500
    )
    if not activities:
        return {"by_stakeholder": {}}

    act_ids = [a.id for a in activities if a.id is not None]
    if not act_ids:
        return {"by_stakeholder": {}}
    tag_rows_raw = (
        await session.execute(
            select(
                TranscriptTag.entity_id,
                TranscriptTag.tag_content,
                TranscriptTag.confidence,
            )
            .where(TranscriptTag.org_id == actor.org_id)
            .where(TranscriptTag.tag_type == TagType.SENTIMENT)
            .where(TranscriptTag.entity_type == "activities")
            .where(TranscriptTag.entity_id.in_(act_ids))
            .where(TranscriptTag.approval_status != TagApprovalStatus.REJECTED)
        )
    ).all()
    if not tag_rows_raw:
        return {"by_stakeholder": {}}

    contact_by_activity: dict[uuid.UUID, uuid.UUID | None] = {
        a.id: a.contact_id for a in activities
    }
    occurred_by_activity = {a.id: a.occurred_at for a in activities}

    def _score_from_content(content: str | None) -> float | None:
        c = content or ""
        try:
            blob = json.loads(c)
        except (json.JSONDecodeError, TypeError):
            try:
                return float(c)
            except (ValueError, TypeError):
                return None
        if isinstance(blob, dict) and "score" in blob:
            try:
                return float(blob["score"])
            except (ValueError, TypeError):
                return None
        return None

    per_contact: dict[uuid.UUID, list[tuple[Any, float, float]]] = {}
    for entity_id, tag_content, tag_conf in tag_rows_raw:
        cid = contact_by_activity.get(entity_id)
        if cid is None:
            continue
        score = _score_from_content(tag_content)
        if score is None:
            continue
        conf = float(tag_conf or 0.0)
        ts = occurred_by_activity.get(entity_id)
        per_contact.setdefault(cid, []).append((ts, score, conf))

    if not per_contact:
        return {"by_stakeholder": {}}

    contact_rows = (
        await session.execute(
            select(Contact.id, Contact.first_name, Contact.last_name)
            .where(Contact.org_id == actor.org_id)
            .where(Contact.id.in_(list(per_contact.keys())))
        )
    ).all()
    name_by_id = {
        r[0]: f"{r[1] or ''} {r[2] or ''}".strip() or None
        for r in contact_rows
    }

    def _trend(samples: list[tuple[Any, float, float]]) -> str:
        ordered = sorted(
            samples,
            key=lambda s: (s[0] is None, s[0]),
        )
        if len(ordered) < 4:
            return "stable"
        first_two = [s[1] for s in ordered[:2]]
        last_two = [s[1] for s in ordered[-2:]]
        delta = (sum(last_two) / 2.0) - (sum(first_two) / 2.0)
        if delta > 0.1:
            return "improving"
        if delta < -0.1:
            return "declining"
        return "stable"

    by_stakeholder: dict[str, dict[str, Any]] = {}
    for cid, samples in per_contact.items():
        total_w = sum(c for _, _, c in samples)
        if total_w > 0:
            avg = sum(s * c for _, s, c in samples) / total_w
        else:
            avg = sum(s for _, s, _ in samples) / max(1, len(samples))
        by_stakeholder[str(cid)] = {
            "contact_name": name_by_id.get(cid),
            "sentiment_avg": round(float(avg), 3),
            "sentiment_trend": _trend(samples),
            "interactions": len(samples),
        }
    return {"by_stakeholder": by_stakeholder}


class SentimentAgent(AgentBase):
    agent_id = "AGT-13"
    version = "0.1.0"
    requires_hitl = True

    SYSTEM_PROMPT = (
        "You score customer sentiment for a sales opportunity. "
        "Given recent activities + last meeting transcript snippet, "
        "return JSON: "
        "  - `score` (float 0..1; 0=hostile, 0.5=neutral, 1=enthusiastic)\n"
        "  - `trend` ('improving' | 'stable' | 'declining' | 'unknown')\n"
        "  - `evidence_quotes` (list of {speaker_hint, quote})\n"
        "  - `confidence_self_assessment` (0..1)\n"
        "  - `narrative` (one-sentence summary)\n"
        "Be conservative. If you have fewer than 2 quoted exchanges, "
        "return trend='unknown' and confidence ≤ 0.5."
    )

    async def _run(
        self,
        *,
        opportunity_id: uuid.UUID,
        linked_entity_type: str = "opportunities",
        linked_entity_id: uuid.UUID | None = None,
        **_kwargs: Any,
    ) -> tuple[LLMResponse, dict[str, Any]]:
        from src.services.activity_service import ActivityService
        from src.services.opportunity_service import OpportunityService

        opp = await OpportunityService(self.session, self.actor).get(opportunity_id)
        acts, _ = await ActivityService(self.session, self.actor).list(
            opportunity_id=opp.id, limit=10,
        )
        activity_lines = "\n".join(
            f"- {a.occurred_at:%Y-%m-%d} [{a.activity_type.value}] "
            f"{a.subject or '(no subject)'}: {(a.body or '')[:300]}"
            for a in acts
        ) or "(no activities)"
        user_msg = (
            f"Opportunity {opp.short_id} '{opp.name}'\n"
            f"stage={opp.stage.value}, heat={opp.heat.value}\n"
            f"Recent activities:\n{activity_lines}\n\n"
            f"Return the JSON now."
        )
        llm_resp = await self._llm.complete(
            system=self.SYSTEM_PROMPT,
            messages=[LLMMessage(role="user", content=user_msg)],
            max_tokens=500,
            temperature=0.1,
        )
        parsed = extract_json_object(llm_resp.content)
        parsed["_meta"] = {
            "opportunity_id": str(opp.id),
            "opportunity_short_id": opp.short_id,
            "agent_id": self.agent_id,
        }
        return llm_resp, parsed
