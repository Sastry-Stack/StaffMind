
from __future__ import annotations

import json
from typing import Any

from src.agents.base import extract_json_object
from src.integrations.llm import LLMMessage, LLMResponse

DOCUMENT_PROMPT_VERSION = "proposal.document.v2"
EMAIL_PROMPT_VERSION = "proposal.email.v2"

DOCUMENT_SECTIONS: tuple[tuple[str, str], ...] = (
    ("executive_summary", "Executive summary"),
    ("scope_approach", "Scope & approach"),
    ("commercials", "Commercials"),
    ("validity_next_steps", "Validity & next steps"),
)

_DOCUMENT_SYSTEM = (
    "You draft the body of a B2B proposal document from a seller to a "
    "customer. The seller is the organisation named in `seller_name`; use "
    "that name and no other when referring to the party making the offer. "
    "This is the DOCUMENT the customer circulates internally — "
    "formal, self-contained, and readable without the covering email.\n"
    "Ground every claim in the provided deal facts. NEVER invent prices, "
    "dates, scope, headcount, timelines or client names. If a fact is absent "
    "from the input, write around it rather than guessing.\n"
    "Plain business tone: evidence before adjectives, no marketing register, "
    "no 'cutting-edge' / 'world-class' / 'synergy'.\n"
    'Return JSON ONLY: {"executive_summary": str, "scope_approach": str, '
    '"commercials": str, "validity_next_steps": str}.\n'
    "Each section is 1-3 short paragraphs of plain prose — no markdown "
    "headings, no bullet characters, the document supplies its own headings. "
    "Return a section as an EMPTY STRING when the input gives you nothing "
    "real to say in it; an omitted section is honest, a padded one is not."
)

_EMAIL_SYSTEM = (
    "You draft the short covering email that carries a proposal from a seller "
    "to their customer. The seller is the organisation named in `seller_name`; "
    "use that name and no other. This is NOT the proposal — the proposal is "
    "attached or follows separately. Do not restate its contents.\n"
    "Four sentences at most: greet the contact by first name, say the proposal "
    "is enclosed and what it is for, note the value and the date it is valid "
    "until when those are provided, and offer to walk them through it.\n"
    "Ground every claim in the provided deal facts. NEVER invent prices, "
    "dates or scope. Plain business tone.\n"
    "The SUBJECT must name the customer's company and the engagement so it is "
    "findable in a crowded inbox — never a bare value.\n"
    "Sign off with the sender_name provided; NEVER a placeholder such as "
    '"[Your Name]". If no sender_name is given, end with "Best regards," and '
    "nothing after it.\n"
    'Return JSON ONLY: {"subject": str, "body_markdown": str}.'
)


def _payload(context: dict[str, Any]) -> str:
    return json.dumps(context, default=str)[:6000]


async def draft_document_sections(
    client: Any, *, context: dict[str, Any]
) -> tuple[dict[str, str] | None, LLMResponse]:
    resp = await client.complete(
        system=_DOCUMENT_SYSTEM,
        messages=[LLMMessage(role="user", content=_payload(context))],
        max_tokens=1200,
        temperature=0.3,
    )
    parsed = extract_json_object(resp.content)
    sections = {
        key: str(parsed.get(key, "")).strip()
        for key, _label in DOCUMENT_SECTIONS
        if str(parsed.get(key, "")).strip()
    }
    return (sections or None), resp


async def draft_covering_email(
    client: Any, *, context: dict[str, Any], sender_name: str | None = None
) -> tuple[dict[str, str] | None, LLMResponse]:
    resp = await client.complete(
        system=_EMAIL_SYSTEM,
        messages=[
            LLMMessage(
                role="user",
                content=_payload({**context, "sender_name": sender_name}),
            )
        ],
        max_tokens=600,
        temperature=0.3,
    )
    parsed = extract_json_object(resp.content)
    subject = str(parsed.get("subject", "")).strip()
    body = str(parsed.get("body_markdown", "")).strip()
    if not subject or not body:
        return None, resp
    return {"subject": subject[:255], "body_markdown": body}, resp


def fallback_document_sections(context: dict[str, Any]) -> dict[str, str]:
    deal = context.get("opportunity_name") or "the engagement"
    account = context.get("account_name")
    money = _money(context)
    offering = context.get("service_offering")

    scope = f"This proposal covers {deal}"
    if offering:
        scope += f", delivered under {offering}"
    scope += (
        ". Scope, deliverables and timelines are as discussed and are confirmed "
        "on acceptance."
    )

    sections = {
        "executive_summary": (
            f"A proposal for {account or 'your organisation'} covering {deal}."
        ),
        "scope_approach": scope,
        "commercials": (
            f"Total contract value: {money}." if money
            else "Commercial terms are as discussed."
        ),
    }
    valid = context.get("validity_until")
    if valid:
        sections["validity_next_steps"] = (
            f"This proposal is valid until {valid}. We are happy to walk through "
            "it and answer any questions."
        )
    else:
        sections["validity_next_steps"] = (
            "We are happy to walk through this proposal and answer any questions."
        )
    return sections


def fallback_covering_email(
    context: dict[str, Any], sender_name: str | None = None
) -> dict[str, str]:
    deal = context.get("opportunity_name") or "your engagement"
    account = context.get("account_name")
    first_name = (context.get("contact_name") or "").split(" ")[0]
    money = _money(context)
    valid = context.get("validity_until")

    subject = f"Proposal — {deal}"
    if account:
        subject = f"Proposal for {account} — {deal}"

    lines = [f"Hi {first_name}," if first_name else "Hello,", ""]
    sent = f"Please find our proposal for {deal} enclosed"
    if money:
        sent += f", at {money}"
    lines.append(sent + ".")
    if valid:
        lines.append(f"It is valid until {valid}.")
    lines.append("Happy to walk you and your team through it whenever suits.")
    lines += ["", "Best regards,"]
    if sender_name:
        lines.append(sender_name)
    return {"subject": subject[:255], "body_markdown": "\n".join(lines)}


def _money(context: dict[str, Any]) -> str | None:
    amount, currency = context.get("amount"), context.get("currency")
    if amount in (None, "") or not currency:
        return None
    try:
        return f"{currency} {float(amount):,.0f}"
    except (TypeError, ValueError):
        return f"{currency} {amount}"
