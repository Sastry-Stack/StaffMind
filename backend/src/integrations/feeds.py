
from __future__ import annotations

import html
import re
from datetime import UTC, date, datetime
from urllib.parse import urljoin, urlsplit

import feedparser
import httpx

from src.core.exceptions import DegradedMode
from src.integrations.http_egress import egress_client
from src.integrations.research_sources import SourcePage

MAX_REDIRECTS = 3
MAX_FEED_BYTES = 5 * 1024 * 1024
_REDIRECTS = frozenset({301, 302, 303, 307, 308})
_TAG_RX = re.compile(r"<[^>]+>")
_WS_RX = re.compile(r"\s+")


def _plain(value: object) -> str:
    text = html.unescape(_TAG_RX.sub(" ", value if isinstance(value, str) else ""))
    return _WS_RX.sub(" ", text).strip()


def _entry_date(entry: feedparser.FeedParserDict) -> date | None:
    stamp = entry.get("published_parsed") or entry.get("updated_parsed")
    if not stamp:
        return None
    try:
        return date(stamp.tm_year, stamp.tm_mon, stamp.tm_mday)
    except ValueError:
        return None


async def _fetch(url: str, transport: httpx.AsyncBaseTransport | None) -> bytes:
    host = urlsplit(url).hostname or ""
    current = url
    for _ in range(MAX_REDIRECTS + 1):
        client, _ = egress_client(current, allowlist=(host,))
        if transport is not None:
            await client.aclose()
            client = httpx.AsyncClient(transport=transport, follow_redirects=False, timeout=15.0)
        try:
            async with client, client.stream("GET", current) as resp:
                location = resp.headers.get("location")
                if resp.status_code in _REDIRECTS and location:
                    current = urljoin(current, location)
                    continue
                if resp.status_code != 200:
                    raise DegradedMode(
                        f"The feed at {host} returned {resp.status_code}.",
                        details={"feed": url, "status": resp.status_code},
                    )
                body = bytearray()
                async for chunk in resp.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > MAX_FEED_BYTES:
                        raise DegradedMode(f"The feed at {host} is larger than a feed can be.")
                return bytes(body)
        except httpx.HTTPError as exc:
            raise DegradedMode(f"The feed at {host} could not be reached: {exc}") from exc
    raise DegradedMode(f"The feed at {host} redirected more than {MAX_REDIRECTS} times.")


async def read_feed(
    url: str, *, transport: httpx.AsyncBaseTransport | None = None
) -> list[SourcePage]:
    parsed = feedparser.parse(await _fetch(url, transport))
    if parsed.get("bozo") and not parsed.entries:
        raise DegradedMode(f"The feed at {urlsplit(url).hostname} could not be read.")
    now = datetime.now(UTC)
    pages: list[SourcePage] = []
    for entry in parsed.entries:
        link = (entry.get("link") or "").strip()
        published = _entry_date(entry)
        if published is None or urlsplit(link).scheme not in ("http", "https"):
            continue
        title = _plain(entry.get("title")) or link
        summary = _plain(entry.get("summary"))
        pages.append(SourcePage(
            url=link,
            domain=(urlsplit(link).hostname or "").lower(),
            title=title[:300],
            text=f"{title}. {summary}" if summary else title,
            published_at=published,
            retrieved_at=now,
            service="newsroom_feed",
        ))
    return pages
