"""The Researcher's prompts and readers.

`read_company_pages` hands Claude the pages the sources fetched — every page
FENCED as untrusted content (H-7) — and asks for cited facts, competitors and
news items as JSON. The reply is a set of *candidates* only: nothing here
decides what is kept. Admission (cited, quoted, dated, in the vocabulary) is
`research_rules`' job, and the runner applies it to everything this returns.

`read_person_pages` does the same for one person, from public professional
sources only: facts about their role and background, and their talks and
posts as items of kind "post".

`summarise_brief` writes the brief's summary on demand and reads only what the
brief already holds (admitted facts, items, slots) — never a page.

`classify_items` is the watch's read: new feed entries and news pages about one
watched company, each page fenced, returned as candidate news items only.

Bump `PROMPT_VERSION_COMPANY` / `PROMPT_VERSION_PERSON` /
`PROMPT_VERSION_SUMMARY` / `PROMPT_VERSION_ITEMS` on any change to the
wording below.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date
from typing import Any

from src.agents.base import extract_json_object
from src.integrations.llm.base import LLMClient, LLMMessage, LLMResponse
from src.integrations.research_sources import SourcePage
from src.services.prompt_hygiene import UNTRUSTED_CONTENT_RULE, fence_untrusted
from src.services.research_rules import (
    COMPANY_FIELDS,
    COMPANY_KINDS,
    ENTRY_KEYS,
    PERSON_FIELDS,
    TONES,
)

PROMPT_VERSION_COMPANY = "researcher.company.v7"
PROMPT_VERSION_PERSON = "researcher.person.v2"
PROMPT_VERSION_SUMMARY = "researcher.summary.v3"
PROMPT_VERSION_ITEMS = "researcher.items.v4"

#: Bounds the prompt: an annual report runs to hundreds of pages of text.
_PAGE_CHARS = 8000

#: Bounds the REPLY. The first live run (Snowflake, 2026-11-05) produced
#: 12.8 KB of JSON and was cut off at the token limit — a failed run that
#: still cost money. A brief shows one value per field, a handful of news
#: items and competitors, so asking for more only buys truncation.
_BOUNDS_COMPANY = (
    "Keep the reply short: at most one fact per field, at most 8 news items "
    "(the most recent and most material first), at most 6 competitors, at "
    "most 10 leadership entries and 10 customers; every quote under 300 "
    "characters; every summary and snapshot one short sentence. "
)
_BOUNDS_ITEMS = (
    "Keep the reply short: at most 10 items, the most material first; every "
    "quote under 300 characters; every summary one short sentence. "
)
_MAX_TOKENS_COMPANY = 8000

#: The first live run filed a company's product launches as "post", a kind
#: kept for a person's talks and posts; a company's read never offers it.
_OPERATIONS_RULE = (
    'Product, partnership and event news is "operations" unless it is a '
    "contract or results. "
)

_SYSTEM_COMPANY = (
    "You are the Researcher for a sales team. You read web pages and filings "
    "about one company and report only what the pages say. "
    "Rules: every entry cites the url of the page it came from (copied exactly "
    "from the page header) and a quote copied word for word from that page's "
    "text — one sentence, unchanged. Give the page's publication date as "
    "published_at (YYYY-MM-DD) when the page states one, else null. "
    "Never guess, estimate or fill in from memory; leave out anything the pages "
    "do not state. No opinions, no sales angle, no pitch, no confidence scores. "
    f"Fact fields are exactly: {', '.join(COMPANY_FIELDS)}. For staff, revenue "
    "and profit give value_number as a plain number (revenue and profit in "
    "units of currency, with the ISO currency code). For leadership also give "
    'value_json as a list of the people named [{"name", "title"}]; for '
    'customers, value_json as a list of the companies named [{"name"}]; '
    "otherwise value_json is null. "
    "For phone give the company's main switchboard number exactly as its own "
    "pages print it (a contact or about page); the quote is the sentence that "
    "prints it; never a person's direct line or a fax number. "
    f"News item kind is exactly one of: {', '.join(sorted(COMPANY_KINDS))}; tone is "
    f"exactly one of: {', '.join(sorted(TONES))}. "
    + _OPERATIONS_RULE
    + "One item per story, even when several pages report it; cite the best page. "
    "Only news about the company "
    "itself, from the last 20 months. Competitors are companies the pages name "
    "as competitors. reason_for_conversation is a short, plain reason a seller "
    "might talk to them now, resting only on the news items (by their url) or "
    "the seller's notes (by their ref); null when there is none. "
    + _BOUNDS_COMPANY
    + "Return only JSON, with no code fence: "
    '{"facts": [{"field", "value", "value_number", "currency", "value_json", '
    '"source_url", "quote", "published_at"}], "competitors": [{"name", "website", "snapshot", '
    '"source_url", "quote", "published_at"}], "items": [{"headline", "summary", '
    '"kind", "tone", "source_url", "quote", "published_at"}], '
    '"reason_for_conversation": {"text", "rests_on": [refs]} | null}. '
    + UNTRUSTED_CONTENT_RULE
)

_COMPETITOR_RULE = (
    " A section of competitor pages follows the company's own. From it, also "
    'return "competitor_items": [{"competitor", "headline", "summary", "kind", '
    '"tone", "source_url", "quote", "published_at"}] — news about that '
    "competitor only, named exactly as the section names it, under the same "
    "rules."
)


def _source(url: str) -> str:
    # The fence's source attribute must not be closable from a crafted URL.
    return url.replace('"', "%22").replace("<", "%3C").replace(">", "%3E")


def _one_line(text: str, limit: int = 120) -> str:
    return " ".join(text.split())[:limit]


def _page_block(page: SourcePage) -> str:
    published = page.published_at.isoformat() if page.published_at else "unknown"
    return (
        f"Page url: {_source(page.url)} | published: {published}\n"
        + fence_untrusted(page.text[:_PAGE_CHARS], source=_source(page.url))
    )


#: A story the subject already holds. The model recognises "the same story under
#: another headline"; the code only routes the merge, deterministically.
_KNOWN_STORIES_HEADER = (
    "News already held (do not report these stories again; if a page is about "
    "one of them, return it with that story's fingerprint in a `same_as` "
    "field instead):"
)
_SAME_AS_RULE = (
    ' An item about a story already held also carries "same_as": that '
    "story's fingerprint, copied exactly; otherwise leave same_as out."
)


def _known_stories_block(known_stories: Sequence[tuple[str, str]]) -> list[str]:
    """The held headlines came from pages: fenced, one per block."""
    if not known_stories:
        return []
    out = [_KNOWN_STORIES_HEADER]
    for fingerprint, headline in known_stories:
        out.append(
            f"Fingerprint: {_one_line(fingerprint, 80)}\n"
            + fence_untrusted(headline, source="held-news")
        )
    return out


async def read_company_pages(
    client: LLMClient,
    *,
    subject_name: str,
    website_domain: str | None,
    pages: Sequence[SourcePage],
    notes: Sequence[Mapping] = (),
    competitor_pages: Mapping[str, Sequence[SourcePage]] | None = None,
    known_stories: Sequence[tuple[str, str]] = (),
) -> tuple[dict[str, Any], LLMResponse]:
    """Ask Claude to read the pages. Returns (parsed JSON or {}, the response);
    an empty dict means the model produced nothing usable — never a guess."""
    parts = [
        # The name may come from a page (a followed company): one short line only.
        f"Company: {_one_line(subject_name)}",
        f"Website: {website_domain or 'unknown'}",
        f"Today: {date.today().isoformat()}",
    ]
    if notes:
        parts.append("Seller's notes:")
        for note in notes:
            ref = str(note.get("ref", ""))
            text = fence_untrusted(str(note.get("text", "")), source=f"note:{_source(ref)}")
            parts.append(f"Note ref: {_source(ref)}\n{text}")
    parts.extend(_known_stories_block(known_stories))
    parts.append("Pages:")
    parts.extend(_page_block(p) for p in pages)
    system = _SYSTEM_COMPANY + (_SAME_AS_RULE if known_stories else "")
    if competitor_pages:
        system += _COMPETITOR_RULE
        for name, cpages in competitor_pages.items():
            # The name came out of a page via the first read: one short line only.
            parts.append(f"Competitor pages for: {_one_line(name)}")
            parts.extend(_page_block(p) for p in cpages)
    resp = await client.complete(
        system=system,
        messages=[LLMMessage(role="user", content="\n\n".join(parts))],
        max_tokens=_MAX_TOKENS_COMPANY,
        temperature=0.1,
    )
    return extract_json_object(resp.content), resp


_PERSON_FACT_FIELDS = tuple(f for f in PERSON_FIELDS if f != "post")
_ENTRY_SHAPE = "{" + ", ".join(f'"{k}"' for k in ENTRY_KEYS) + "}"

_SYSTEM_PERSON = (
    "You are the Researcher for a sales team. You read public web pages about "
    "one person in their professional role and report only what the pages say "
    "about their work: role, background, talks and posts. Nothing about their "
    "private life, family, health, beliefs or contact details. "
    "Rules: every entry cites the url of the page it came from (copied exactly "
    "from the page header) and a quote copied word for word from that page's "
    "text — one sentence, unchanged. Give the page's publication date as "
    "published_at (YYYY-MM-DD) when the page states one, else null. "
    "Never guess, estimate or fill in from memory; leave out anything the pages "
    "do not state, and anything about a different person of the same name. "
    "No opinions, no sales angle, no pitch, no confidence scores. "
    f"Fact fields are exactly: {', '.join(_PERSON_FACT_FIELDS)}. For career and "
    "education also give value_json as a list of entries "
    f"[{_ENTRY_SHAPE}] (from and to as the "
    "pages state them, to null when current); otherwise value_json is null. "
    'Talks and posts are items of kind "post"; tone is exactly one of: '
    f"{', '.join(sorted(TONES))}. reason_for_conversation is a short, plain "
    "reason a seller might talk to them now, resting only on the items (by their "
    "url) or the seller's notes (by their ref); null when there is none. "
    "Keep the reply short: at most one fact per field, at most 10 career and "
    "education entries, at most 8 posts; every quote under 300 characters; "
    "every summary one short sentence. "
    "Return only JSON, with no code fence: "
    '{"facts": [{"field", "value", "value_json", "source_url", "quote", '
    '"published_at"}], "items": [{"headline", "summary", "kind", "tone", '
    '"source_url", "quote", "published_at"}], '
    '"reason_for_conversation": {"text", "rests_on": [refs]} | null}. '
    + UNTRUSTED_CONTENT_RULE
)


async def read_person_pages(
    client: LLMClient,
    *,
    person_name: str,
    company_name: str | None,
    website_domain: str | None,
    pages: Sequence[SourcePage],
    notes: Sequence[Mapping] = (),
) -> tuple[dict[str, Any], LLMResponse]:
    """Ask Claude to read the pages about one person. Returns (parsed JSON or
    {}, the response); an empty dict means nothing usable — never a guess."""
    parts = [
        # Names come from the record a person typed: one short line each.
        f"Person: {_one_line(person_name)}",
        f"Company: {_one_line(company_name) if company_name else 'unknown'}",
        f"Company website: {website_domain or 'unknown'}",
        f"Today: {date.today().isoformat()}",
    ]
    if notes:
        parts.append("Seller's notes:")
        for note in notes:
            ref = str(note.get("ref", ""))
            text = fence_untrusted(str(note.get("text", "")), source=f"note:{_source(ref)}")
            parts.append(f"Note ref: {_source(ref)}\n{text}")
    parts.append("Pages:")
    parts.extend(_page_block(p) for p in pages)
    resp = await client.complete(
        system=_SYSTEM_PERSON,
        messages=[LLMMessage(role="user", content="\n\n".join(parts))],
        max_tokens=3000,
        temperature=0.1,
    )
    return extract_json_object(resp.content), resp


_SYSTEM_SUMMARY = (
    "You are the Researcher for a sales team. You are given a company brief that "
    "was already assembled from cited sources: five slots, the facts about the "
    "company and its news. Write a short plain-English summary of it for the "
    "seller, a few sentences or a handful of bullets. Use only what the brief "
    "states; never add a fact, number, name or date that is not in it, and say "
    "nothing about what was not found. No opinions, no sales angle, no pitch, no "
    "confidence scores. A source with read_on was read on that date and states "
    "no publication date: never present that date as when something was "
    "published or happened. "
    'Return only JSON: {"summary_markdown": str}. '
    + UNTRUSTED_CONTENT_RULE
)


def _cited(source: Mapping | None) -> dict[str, Any] | None:
    if not source:
        return None
    return {
        "title": _one_line(str(source.get("title", ""))),
        "url": _source(str(source.get("url", ""))),
        # A read date is when the page was read, not when it was published
        # (owner decision 2026-11-05): say which, so the summary can't pass
        # one off as the other.
        **(
            {"read_on": str(source.get("published_at") or "unknown")}
            if source.get("date_basis") == "read"
            else {"published_at": str(source.get("published_at") or "unknown")}
        ),
        "quote": fence_untrusted(
            str(source.get("quote", "")), source=_source(str(source.get("url", "")))
        ),
    }


def _fenced(text: Any, source: Mapping | None) -> str | None:
    """Text that came out of a page (a slot value, a researched value, a
    headline or summary), fenced as data like the quote it rests on."""
    if text is None or not str(text).strip():
        return None
    url = _source(str((source or {}).get("url", "")))
    return fence_untrusted(str(text), source=url or "research")


def summary_input(brief: Mapping[str, Any]) -> dict[str, Any]:
    """The admitted brief — slots, rows, items — and nothing else. Everything
    that came from a page is fenced: values, headlines, summaries and quotes."""
    name = brief.get("record", {}).get("name")
    return {
        "company": _one_line(str(name)) if name else None,
        "slots": [
            {
                "label": s["label"],
                "value": _fenced(s.get("value"), s.get("source")),
                "source": _cited(s.get("source")),
            }
            for s in brief.get("at_a_glance", ())
            if s.get("value")
        ],
        "about": [
            {
                "label": r["label"],
                "record_value": r.get("record_value"),
                "researched": {
                    "value": _fenced(r["research"]["value"], r["research"].get("source")),
                    "source": _cited(r["research"].get("source")),
                }
                if r.get("research")
                else None,
            }
            for r in brief.get("about_company", {}).get("rows", ())
            if r.get("record_value") or r.get("research")
        ],
        "news": [
            {
                "headline": _fenced(i.get("headline"), i.get("source")),
                "summary": _fenced(i.get("summary"), i.get("source")),
                "kind": i.get("kind"),
                "tone": i.get("tone"),
                "source": _cited(i.get("source")),
            }
            for i in brief.get("news", {}).get("items", ())
        ],
    }


async def summarise_brief(
    client: LLMClient, *, brief: Mapping[str, Any]
) -> tuple[str, LLMResponse]:
    """Narrate the brief. Returns (summary text or "", the response)."""
    import json

    resp = await client.complete(
        system=_SYSTEM_SUMMARY,
        messages=[
            LLMMessage(
                role="user",
                content=json.dumps(summary_input(brief), default=str, ensure_ascii=False),
            )
        ],
        max_tokens=600,
        temperature=0.2,
    )
    return str(extract_json_object(resp.content).get("summary_markdown") or "").strip(), resp


_SYSTEM_ITEMS = (
    "You are the Researcher for a sales team. You are given new feed entries and "
    "news pages that may concern one company, and you report the news items "
    "they contain about that company only. Leave out anything about a different "
    "company, anything the pages do not state, and anything that is not news. "
    "Rules: every item cites the url of the page it came from (copied exactly "
    "from the page header) and a quote copied word for word from that page's "
    "text — one sentence, unchanged. Give the page's publication date as "
    "published_at (YYYY-MM-DD) when the page states one, else null. "
    "Never guess, estimate or fill in from memory. No opinions, no sales angle, "
    "no pitch, no confidence scores. "
    f"Kind is exactly one of: {', '.join(sorted(COMPANY_KINDS))}; tone is exactly one "
    f"of: {', '.join(sorted(TONES))}. " + _OPERATIONS_RULE + "A regulator's action or "
    "warning about the company is kind compliance. One item per story; headline "
    "in plain words. "
    + _BOUNDS_ITEMS
    + 'Return only JSON, with no code fence: {"items": [{"headline", "summary", "kind", "tone", '
    '"source_url", "quote", "published_at"}]}. '
    + UNTRUSTED_CONTENT_RULE
)


async def classify_items(
    client: LLMClient,
    *,
    subject_name: str,
    candidates: Sequence[SourcePage],
    known_stories: Sequence[tuple[str, str]] = (),
) -> tuple[dict[str, Any], LLMResponse]:
    """Ask Claude which of the candidate pages are news about the company, as
    items. Returns (parsed JSON or {}, the response); every page is fenced and
    nothing here decides what is kept — admission is `research_rules`'."""
    parts = [
        # The name came from a record or a follow: one short line only.
        f"Company: {_one_line(subject_name)}",
        f"Today: {date.today().isoformat()}",
        *_known_stories_block(known_stories),
        "Pages:",
    ]
    parts.extend(_page_block(p) for p in candidates)
    resp = await client.complete(
        system=_SYSTEM_ITEMS + (_SAME_AS_RULE if known_stories else ""),
        messages=[LLMMessage(role="user", content="\n\n".join(parts))],
        max_tokens=3000,
        temperature=0.1,
    )
    return extract_json_object(resp.content), resp
