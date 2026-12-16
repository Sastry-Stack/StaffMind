"""Live smoke test for company research: real Exa, real Claude, real money.

Run this only on purpose. Every run spends a little Exa and Claude money,
recorded on the research ledger like any other run, and it creates real
accounts in the target org.

    docker exec pinacca-api python scripts/research_live_smoke.py --org pinacca \
        --company "Snowflake=snowflake.com" --company "Gong=gong.io"

For each company it creates an account (unless one with that name already
exists), runs the Researcher synchronously, and prints what the brief shows:
the run's ending, every admitted fact with its source and date, the news
items, the competitors, and the cost lines. The process exits non-zero when
a run does not end `done`, or a done run admitted nothing, so it can gate a
deploy.

It never runs in CI and never runs from pytest: no test may call Exa,
or SEC (plan, Global Constraints).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from decimal import Decimal

from sqlalchemy import func, select

from src.db.session import get_session_factory
from src.integrations.research_sources import live_sources_for_org
from src.models.account import Account
from src.models.organization import Organization
from src.models.research import ResearchCompetitor, ResearchCost, ResearchFact, ResearchItem
from src.schemas.account import AccountCreate
from src.services.account_service import AccountService
from src.services.llm_resolver import resolve_llm_client
from src.services.org_settings_service import OrgSettingsService
from src.services.research_brief_service import ResearchBriefService
from src.services.research_runner import ResearchRunner
from src.models.user import User, UserRole
from src.services.base import ActorContext
from src.services.research_service import ResearchService


def _parse(spec: str) -> tuple[str, str | None]:
    name, _, site = spec.partition("=")
    return name.strip(), (site.strip() or None)


async def _one(org_slug: str, name: str, website: str | None, region_id: str | None) -> bool:
    factory = get_session_factory()
    async with factory() as s:
        org = (
            await s.execute(select(Organization).where(Organization.slug == org_slug))
        ).scalar_one()
        # Act as the org's first active admin: creating an account is a
        # person's action (the system actor may not write pipeline records).
        admin = (
            await s.execute(
                select(User)
                .where(User.org_id == org.id)
                .where(User.role == UserRole.ORG_ADMIN)
                .where(User.is_active.is_(True))
                .order_by(User.created_at)
            )
        ).scalars().first()
        if admin is None:
            print(f"no active org admin in org {org_slug}")
            return False
        actor = ActorContext(
            org_id=admin.org_id, user_id=admin.id, role=admin.role.value,
            region_id=admin.region_id, is_restricted_partner=admin.is_restricted_partner,
        )
        settings = await OrgSettingsService(s, actor).get_settings()
        if not settings.research_enabled:
            print("research is switched off for this org; switch it on in Settings first")
            return False

        account = (
            await s.execute(
                select(Account)
                .where(Account.org_id == org.id)
                .where(func.lower(Account.name) == name.lower())
                .where(Account.is_deleted.is_(False))
            )
        ).scalars().first()
        if account is None:
            payload = {"name": name, "website": website}
            if region_id:
                payload["region_id"] = region_id
            account = await AccountService(s, actor).create(AccountCreate(**payload))
        store = ResearchService(s, actor)
        subject = await store.subject_for("accounts", account.id, create=True)
        await s.commit()

        sources = await live_sources_for_org(s, org.id)
        llm = await resolve_llm_client(s, actor, "AGT-RESEARCHER")
        print(f"\n=== {name} ({website or 'no website'}) ===")
        print("services available:", sources.services_available())
        run = await ResearchRunner(s, actor, sources=sources, llm=llm).run(
            subject.id, trigger="on_demand"
        )
        await s.commit()
        print(f"run: {run.status} · sources {run.sources_count} · note: {run.note}")

        facts = (
            await s.execute(select(ResearchFact).where(ResearchFact.subject_id == subject.id))
        ).scalars().all()
        for f in facts:
            # A read date (the page stated none) is marked, as the brief says it.
            when = f"as of {f.published_at}" if f.date_basis == "read" else f"{f.published_at}"
            print(f"  fact {f.field}: {f.value!r} [{when}] {f.source_url}")
            print(f"       quote: {f.quote[:140]!r}")
        items = (
            await s.execute(select(ResearchItem).where(ResearchItem.subject_id == subject.id))
        ).scalars().all()
        for i in items:
            print(f"  item [{i.kind}/{i.tone}] {i.published_at} {i.headline[:90]!r} ({i.service})")
        comps = (
            await s.execute(
                select(ResearchCompetitor).where(ResearchCompetitor.subject_id == subject.id)
            )
        ).scalars().all()
        print(f"  competitors: {len(comps)}")
        costs = (
            await s.execute(
                select(ResearchCost.service, func.sum(ResearchCost.amount_usd))
                .where(ResearchCost.run_id == run.id)
                .group_by(ResearchCost.service)
            )
        ).all()
        total = sum((c[1] for c in costs), Decimal("0"))
        print("  cost:", {svc: str(amt) for svc, amt in costs}, "total", total)

        brief = await ResearchBriefService(s, actor).brief("accounts", account.id)
        print("  at a glance:")
        for slot in brief["at_a_glance"]:
            print(f"    {slot['label']}: {slot['value'] or slot['looked_for'] or '—'}")
        print("  services missing:", brief.get("services_missing"))
        await s.commit()
        return run.status == "done" and (bool(facts) or bool(items))


def _explain() -> None:
    """Print every candidate the model proposed that admission dropped, with
    the first check it failed — to tune prompts against real pages."""
    from src.services import research_rules as rr

    def why(c, pages, field_ok: bool, *, news: bool = False) -> str:
        if not field_ok:
            return "field/kind outside the vocabulary"
        page = rr._cited_page(c, pages)
        if page is None:
            return "cited url not fetched, or quote not on the page"
        # A fact falls back to the read date; only a news item needs its own.
        if news and rr._admitted_date(c, page) is None:
            return "no date (neither the model nor the page gives one)"
        return "number not stated in the quote (or other check)"

    real_fact, real_item = rr.admit_fact, rr.admit_item

    def admit_fact(c, pages, *, allowed_fields):
        out = real_fact(c, pages, allowed_fields=allowed_fields)
        if out is None:
            print(f"  DROP fact {c.get('field')!r}: {why(c, pages, c.get('field') in allowed_fields)}"
                  f" · {str(c.get('source_url'))[:80]}")
        return out

    def admit_item(c, pages, *, subject_domain, kinds=rr.KINDS):
        out = real_item(c, pages, subject_domain=subject_domain, kinds=kinds)
        if out is None:
            ok = c.get("kind") in kinds and c.get("kind") in rr.KINDS and c.get("tone") in rr.TONES
            print(f"  DROP item {str(c.get('headline'))[:60]!r}: {why(c, pages, ok, news=True)}")
        return out

    rr.admit_fact, rr.admit_item = admit_fact, admit_item


async def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--org", required=True, help="organization slug")
    ap.add_argument("--company", action="append", required=True, help='"Name=website"')
    ap.add_argument("--region-id", default=None)
    ap.add_argument("--explain", action="store_true", help="print what admission dropped, and why")
    args = ap.parse_args()
    if args.explain:
        _explain()
    ok = True
    for spec in args.company:
        name, site = _parse(spec)
        ok = await _one(args.org, name, site, args.region_id) and ok
    print(json.dumps({"ok": ok}))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
