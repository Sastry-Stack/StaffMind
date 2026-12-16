"""draft_follow_up_email — the shared follow-up drafting skill.

One skill, two callers (004 §3 reuse law): the Scribe's post-meeting pipeline
and Ask StaffMind's conversational "draft my follow-up". Prompt version
`scribe.follow_up.v1` — bump on any prompt change.

Grounding law: every claim in the draft must come from the supplied summary/
commitments; the model is instructed never to invent facts, prices, or dates,
and callers surface the draft for human approval before any send (the
customer-visible L1 floor lives in the engine, not here).
"""

from __future__ import annotations

import json
from typing import Any

from src.agents.base import extract_json_object
from src.integrations.llm import LLMMessage, LLMResponse
from src.services.prompt_hygiene import UNTRUSTED_CONTENT_RULE, fence_untrusted

# v3: sign with the real sender's name — a customer must never receive a
# "[Your Name]" placeholder. (v2 added H-7 injection fencing.)
PROMPT_VERSION = "scribe.follow_up.v4"  # v4: seller not hardcoded to the vendor

_SYSTEM = (
    # The vendor was named here until 2026-10-05, so every tenant's
    # follow-up emails were written as though Pinacca had sent them.
    # Left generic: this email is signed by a named person, and the
    # organisation behind them is not something the model should assert.
    "You draft a short, professional follow-up email from a seller "
    "to their customer after a meeting. Ground EVERY claim in "
    "the provided summary/commitments — never invent facts, prices, "
    "or dates. Plain business tone (evidence before adjectives). "
    'Return JSON: {"subject": str, "body_markdown": str}. '
    "The body: thank them, recap the 2-4 key points, list what we "
    "owe them (from commitments), propose the stated next step. "
    "Sign off with the sender_name provided in the input — NEVER a "
    'placeholder like "[Your Name]". If no sender_name is given, end '
    'with "Best regards," and nothing after it. '
    + UNTRUSTED_CONTENT_RULE
)


async def draft_follow_up_email(
    client: Any,
    *,
    summary: dict[str, Any],
    commitments: list[dict[str, Any]],
    opportunity_name: str,
    sender_name: str | None = None,
) -> tuple[dict[str, str] | None, LLMResponse]:
    """Returns ({subject, body_markdown}, llm_response) or (None, response)
    when the model produced no valid draft — callers must treat None as
    'nothing to queue', never fabricate."""
    resp = await client.complete(
        system=_SYSTEM,
        messages=[
            LLMMessage(
                role="user",
                # H-7: the summary derives from an EXTERNAL transcript —
                # fence it so a hostile meeting participant cannot steer
                # the draft with embedded instructions.
                content=json.dumps(
                    {
                        "meeting_summary": fence_untrusted(
                            json.dumps(summary, default=str),
                            source="meeting_summary",
                        ),
                        "our_commitments": commitments,
                        "opportunity": opportunity_name,
                        "sender_name": sender_name,
                    },
                    default=str,
                )[:12000],
            )
        ],
        max_tokens=700,
        temperature=0.3,
    )
    draft = extract_json_object(resp.content)
    subject = str(draft.get("subject", "")).strip()
    body = str(draft.get("body_markdown", "")).strip()
    if not subject or not body:
        return None, resp
    return {"subject": subject, "body_markdown": body}, resp
