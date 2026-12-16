"""Notion recording-provider adapter — Phase 2b.

Spec: §09.08 notion, IR-8 degraded-mode. Tertiary recording provider
when Teams + Fireflies are unavailable per customer-consent preference.

Used here as a transcript SOURCE only (Notion as a meeting-notes
storage). The StaffMind does NOT push notes BACK to Notion.
"""

from __future__ import annotations

import httpx

from src.core.config import get_settings
from src.core.exceptions import DegradedMode
from src.core.logging import get_logger

log = get_logger(__name__)


_API = "https://api.notion.com/v1"

_MOCK_TRANSCRIPT = """\
[mock notion page text]
Meeting: Customer review — Acme Q2 pilot
Attendees: Jane Doe (Acme), Hema (Pinacca)

Notes:
- Confirmed $200k Q2 budget envelope; pilot scope agreed.
- Action (us): proposal by Friday, referenced to Azure + .NET 8.
- Action (them): security review of SOW within 5 business days.
- Risk: competing vendors haven't been ruled out yet.
"""


async def fetch_transcript(page_id: str) -> str:
    cfg = get_settings()
    if cfg.NOTION_DEV_MOCK:
        log.info("notion.fetch_transcript.mock", page_id=page_id)
        return _MOCK_TRANSCRIPT
    if not cfg.NOTION_API_KEY:
        raise DegradedMode("Notion API key not configured.")
    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.get(
                f"{_API}/blocks/{page_id}/children?page_size=100",
                headers={
                    "Authorization": f"Bearer {cfg.NOTION_API_KEY}",
                    "Notion-Version": "2022-06-28",
                },
            )
    except httpx.HTTPError as exc:
        raise DegradedMode(f"Notion fetch failed: {exc}") from exc
    if resp.status_code != 200:
        raise DegradedMode(
            f"Notion returned {resp.status_code}.",
            details={"body": resp.text[:300]},
        )
    data = resp.json()
    # Flatten the block payload into plain text.
    pieces: list[str] = []
    for block in data.get("results", []):
        block_type = block.get("type")
        content = block.get(block_type, {})
        text_field = content.get("rich_text", []) if isinstance(content, dict) else []
        for t in text_field:
            if isinstance(t, dict) and "plain_text" in t:
                pieces.append(t["plain_text"])
        pieces.append("\n")
    return "".join(pieces)
