
from __future__ import annotations

import json
from typing import Any

from src.agents.base import extract_json_object
from src.integrations.llm import LLMMessage, LLMResponse
from src.services.prompt_hygiene import UNTRUSTED_CONTENT_RULE, fence_untrusted

PROMPT_VERSION = "scribe.follow_up.v4"

_SYSTEM = (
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
    resp = await client.complete(
        system=_SYSTEM,
        messages=[
            LLMMessage(
                role="user",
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
