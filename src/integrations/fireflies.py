"""Fireflies recording-provider adapter — Phase 2b.

Spec: §09.07 fireflies, IR-8 degraded-mode.

Used as the secondary recording provider when Teams native recording is
unavailable per customer-consent preference. Adapter exposes one async
function `fetch_transcript(transcript_url)` that returns the raw text.

Mock mode returns a deterministic synthetic transcript so the processing
pipeline can be exercised without an API key.
"""

from __future__ import annotations

import httpx

from src.core.config import get_settings
from src.core.exceptions import DegradedMode
from src.core.logging import get_logger

log = get_logger(__name__)


_API = "https://api.fireflies.ai/graphql"

_MOCK_TRANSCRIPT = """\
[mock fireflies transcript]
Jane Doe (Acme): Thanks for taking the time today. We've been evaluating
your application modernization offering against two other vendors.

Pinacca (Hema): Of course. Where are you in the process?

Jane Doe: We've got board approval for the budget — $200k, split across
discovery and a 90-day pilot. Decision by end of Q2.

Pinacca (Hema): That timing works for us. Action: I'll send a tailored
proposal by Friday. You'll loop in your security team for the SOW review.

Jane Doe: Sounds good. One concern — we don't want a generic deck.
Please reference our existing tech stack (Azure + .NET 8).
"""


async def fetch_transcript(transcript_id: str) -> str:
    cfg = get_settings()
    if cfg.FIREFLIES_DEV_MOCK:
        log.info("fireflies.fetch_transcript.mock", id=transcript_id)
        return _MOCK_TRANSCRIPT
    if not cfg.FIREFLIES_API_KEY:
        raise DegradedMode("Fireflies API key not configured.")
    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.post(
                _API,
                headers={
                    "Authorization": f"Bearer {cfg.FIREFLIES_API_KEY}",
                    "Content-Type": "application/json",
                },
                json={
                    "query": (
                        "query Transcript($id: String!) "
                        "{ transcript(id: $id) "
                        "{ id title transcript_text } }"
                    ),
                    "variables": {"id": transcript_id},
                },
            )
    except httpx.HTTPError as exc:
        raise DegradedMode(f"Fireflies fetch failed: {exc}") from exc
    if resp.status_code != 200:
        raise DegradedMode(
            f"Fireflies returned {resp.status_code}.",
            details={"body": resp.text[:300]},
        )
    data = resp.json()
    text = (
        data.get("data", {})
        .get("transcript", {})
        .get("transcript_text")
    )
    if not text:
        raise DegradedMode("Fireflies transcript missing text body.")
    return str(text)
