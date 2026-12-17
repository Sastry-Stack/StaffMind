
from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Sequence
from dataclasses import asdict, replace
from decimal import Decimal
from typing import Any

from sqlalchemy import select

from src.core.exceptions import Conflict, ResearchCapped, UseThisNeedsConfirm, Validation
from src.core.logging import get_logger
from src.models.account import Account
from src.models.agent_decision import AgentDecision
from src.models.industry_type import IndustryType
from src.models.research import (
    ResearchCompetitor,
    ResearchCost,
    ResearchFact,
    ResearchItem,
    ResearchRun,
    ResearchSubject,
)
from src.models.user import User
from src.services import research_rules
from src.services.base import TenantScopedService
from src.services.research_ledger_service import ResearchLedgerService
from src.services.research_rules import FactView, ItemView
from src.services.research_service import (
    BRIEF_KINDS,
    ResearchService,
    item_dict,
    source_view,
)

log = get_logger(__name__)


def _summary_fallback(brief: dict[str, Any]) -> str:
    figures = [f"{f['label']}: {f['value']}" for f in brief.get("key_figures", ())]
    return "\n".join([
        *([f"Key figures: {'; '.join(figures)}"] if figures else []),
        *(
            f"{s['label']}: {s['value'] or s.get('looked_for') or 'Nothing yet.'}"
            for s in brief["at_a_glance"]
        ),
    ])


KINDS = BRIEF_KINDS
NEWS_ON_BRIEF = 20
PEOPLE_KNOWN_LIMIT = 10
COMPETITOR_LATEST = 2
CONNECTABLE = ("exa",)

PERSON_ITEMS = 10
COUNTS_TOWARD = "its cost of acquisition"
NEWS_NOT_FOUND = (
    "Looked for, not found: news on ownership, results, contracts, compliance, security, "
    "operations or leadership."
)

ACCOUNT_FIELDS: dict[str, tuple[str, ...]] = {
    "industry": ("industry_type_id",),
    "staff": ("employee_count",),
    "revenue": ("public_revenue_usd", "revenue_band"),
    "headquarters": ("address_city", "country"),
    "website": ("website",),
    "ownership": ("ownership",),
}
STAFFING_ACCOUNT_FIELDS: dict[str, tuple[str, ...]] = {
    **ACCOUNT_FIELDS,
    "headquarters": ("address_city", "address_state"),
    "phone": ("phone",),
}

LEAD_FIELDS: dict[str, tuple[str, ...]] = {
    "industry": ("company_industry_type_id",),
    "staff": ("company_employee_count",),
    "headquarters": ("company_city", "company_country"),
    "website": ("company_website",),
}
_LEAD_COLUMN = {
    "industry_type_id": "company_industry_type_id",
    "employee_count": "company_employee_count",
    "address_city": "company_city",
    "country": "company_country",
    "website": "company_website",
}
_TITLE = {"leads": "contact_title", "contacts": "title"}

_STATUS_LABELS = {
    "prospect": "Prospect",
    "active_customer": "Active customer",
    "inactive": "Inactive",
    "lost": "Lost",
    "do_not_pursue": "Do not pursue",
}


def _fact_view(row: ResearchFact) -> FactView:
    return FactView(
        field=row.field, value=row.value, value_number=row.value_number,
        source=source_view(row), run_id=row.run_id, id=row.id, value_json=row.value_json,
        currency=row.currency,
    )


def _check_kind(kind: str) -> None:
    if kind not in KINDS:
        raise Validation(f"Unknown brief kind '{kind}'.", details={"allowed": list(KINDS)})


def _slot_looked(key: str, company: bool, person: bool, *, records: bool) -> bool:
    if key == "who_we_know":
        return records
    if key == "meeting":
        return person
    if key == "reason":
        return company or person
    return company


def _services_missing(runs: Sequence[ResearchRun]) -> list[str]:
    missing = {s for r in runs for s in (r.missing_services or ()) if s in CONNECTABLE}
    return [research_rules.SERVICE_LABELS[s] for s in CONNECTABLE if s in missing]


def _run_view(run: ResearchRun | None) -> dict[str, Any] | None:
    if run is None:
        return None
    return {
        "id": run.id,
        "status": run.status,
        "trigger": run.trigger,
        "finished_at": run.finished_at,
        "note": run.note,
    }


def _activity_view(a: Any) -> dict[str, Any]:
    return {
        "id": a.id,
        "type": getattr(a.activity_type, "value", a.activity_type),
        "subject": a.subject,
        "occurred_at": a.occurred_at,
    }


def _service_order(service: str) -> tuple[int, int]:
    order = research_rules.SERVICES
    return (1 if service == "claude" else 0, order.index(service) if service in order else 99)


class ResearchBriefService(TenantScopedService):
    async def glance(self, account_id: uuid.UUID) -> dict[str, Any]:
        store = ResearchService(self.session, self.actor)
        await store._require_enabled()
        _, company, _ = await store.record_subjects("accounts", account_id, create=False)
        facts = await self._facts(company.id) if company else {}
        what = facts.get("what_they_do")
        return {
            "researched": bool(company and company.last_run_id),
            "what_they_do": {"value": what.value, "source": asdict(what.source)} if what else None,
            "key_figures": [asdict(f) for f in research_rules.key_figures(facts)],
        }

    async def brief(self, kind: str, record_id: uuid.UUID) -> dict[str, Any]:
        store = ResearchService(self.session, self.actor)
        await store._require_enabled()
        _check_kind(kind)
        record, company, person = await store.record_subjects(kind, record_id, create=True)
        account = await self._account_of(kind, record)
        latest = await self._latest_or_queue(store, company)
        person_latest = (
            await self._latest_or_queue(store, person)
            if person is not None and await store._person_enabled()
            else (await store.latest_run(person.id) if person is not None else None)
        )
        done = await self._run(company.last_run_id) if company else None
        person_done = await self._run(person.last_run_id) if person else None
        looked = done is not None and "exa" not in (done.missing_services or ())
        person_looked = person_done is not None and "exa" not in (
            person_done.missing_services or ()
        )

        facts = await self._facts(company.id) if company else {}
        person_facts = await self._facts(person.id) if person else {}
        items, items_total = (
            await store.item_page(company.id, offset=0, limit=NEWS_ON_BRIEF)
            if company
            else ([], 0)
        )
        new_ids = (
            research_rules.new_since(items, await store.last_viewed_at(company.id))
            if company
            else frozenset()
        )
        competitors, competitor_items = (
            await self._competitors(store, company) if company else ([], [])
        )
        people = await self._people_known(account.id) if kind == "accounts" else []
        reason = (
            await self._reason(person_done, person.id) if person else None
        ) or (await self._reason(done, company.id) if company else None)
        values, typed, writable = await self._company_record(store, kind, record, account)
        company_name = (
            account.name if account is not None
            else (company.display_name if company is not None else None)
        )

        slots = research_rules.at_a_glance(
            kind=kind,
            record={**values, "title": getattr(record, _TITLE[kind]) if kind in _TITLE else None},
            company_facts=facts, person_facts=person_facts, items=items,
            competitor_items=competitor_items, people_known=people, reason=reason,
            new_ids=new_ids,
        )
        slots = [
            s
            if _slot_looked(s.key, looked, person_looked, records=done is not None)
            else replace(s, looked_for=None)
            for s in slots
        ]
        staffing = account is not None and account.division == "staffing"
        rows = research_rules.record_rows(
            kind, values, typed, facts, writable=writable,
            rows_spec=(
                research_rules.STAFFING_ABOUT_COMPANY_ROWS if staffing
                else research_rules.ABOUT_COMPANY_ROWS
            ),
            hq_as_city_state=staffing,
        )

        out: dict[str, Any] = {
            "kind": kind,
            "record": await self._header(kind, record, company_name, account),
            "run": _run_view(latest),
            "researched": await self._researched(
                [r for r in (done, person_done) if r is not None],
                (company or person).id if (company or person) else None,
                company_name,
            ),
            "key_figures": (
                [asdict(f) for f in research_rules.key_figures(facts)]
                if kind in research_rules.KEY_FIGURE_KINDS
                else []
            ),
            "at_a_glance": [asdict(s) for s in slots],
            "about_company": {
                "rows": [asdict(r) for r in rows],
                "not_found": [
                    r.label
                    for r in rows
                    if looked and r.research is None
                    and r.field not in research_rules.RECORD_ONLY_ROWS
                ],
                "ask_for_website": latest is not None and latest.status == "ambiguous",
            },
            "competitors": {
                "items": competitors,
                "editable": company is not None,
            },
            "news": {
                "items": [item_dict(v) for v in items],
                "total": items_total,
                "new_ids": [v.id for v in items if v.id in new_ids],
                "not_found": NEWS_NOT_FOUND if looked and not items else None,
            },
            "capped": await self._capped((company or person).id) if (company or person) else None,
            "services_missing": _services_missing(
                [r for r in (done, person_done) if r is not None]
                or [r for r in (latest, person_latest) if r is not None]
            ),
        }
        if kind == "accounts":
            out["people"] = {
                "known": people,
                "found": research_rules.people_found(
                    facts.get("leadership"), await self._contact_names(account.id)
                ),
            }
        else:
            out["person_run"] = _run_view(person_latest)
            out["about_prospect"] = research_rules.prospect_card(
                person_facts=person_facts,
                items=(
                    (await store.item_page(person.id, offset=0, limit=PERSON_ITEMS))[0]
                    if person
                    else []
                ),
                reason=reason,
                in_common=await store.in_common_customers(company.id) if company else [],
                contact_so_far=await self._contact_so_far(kind, record.id),
            )
        return out


    async def summary(
        self, kind: str, record_id: uuid.UUID, llm: Any = None
    ) -> dict[str, Any]:
        from src.agents import skill_research
        from src.integrations.llm.base import LLMResponse  # noqa: F401
        from src.integrations.research_sources import CostLine
        from src.models.agent_decision import HitlStatus

        brief = await self.brief(kind, record_id)
        fallback = _summary_fallback(brief)
        version = skill_research.PROMPT_VERSION_SUMMARY
        plain = {"text": fallback, "decision_id": None, "prompt_version": version}

        store = ResearchService(self.session, self.actor)
        _, company, person = await store.record_subjects(kind, record_id)
        subject, done = None, None
        for candidate in (company, person):
            if candidate is not None and candidate.last_run_id is not None:
                subject, done = candidate, await self._run(candidate.last_run_id)
                break
        if subject is None or done is None:
            return plain
        ledger = ResearchLedgerService(self.session, self.actor)
        try:
            await ledger.assert_can_spend(subject.id)
        except ResearchCapped:
            return plain
        try:
            if llm is None:
                from src.services.llm_resolver import resolve_llm_client

                llm = await resolve_llm_client(self.session, self.actor, "AGT-RESEARCHER")
            text, resp = await skill_research.summarise_brief(llm, brief=brief)
        except Exception as exc:
            log.warning("research.summary_failed", error=str(exc), exc_info=True)
            return plain
        await ledger.record_costs(
            done,
            [
                CostLine("claude", resp.input_tokens, "tokens_in", resp.cost_usd),
                CostLine("claude", resp.output_tokens, "tokens_out", Decimal("0")),
            ],
        )
        if not text or resp.truncated:
            return plain

        about_person = kind != "accounts"
        decision = AgentDecision(
            org_id=self.org_id,
            agent_id="researcher.summary",
            agent_version="1",
            triggered_by="on_demand",
            input_summary=(
                f"summary of a {kind[:-1]} brief"
                if about_person
                else f"summary of the brief for {brief['record']['name']}"
            ),
            output=(
                {"summary_chars": len(text)} if about_person else {"summary_markdown": text}
            ),
            confidence=resp.confidence,
            rationale=resp.rationale,
            latency_ms=0,
            llm_provider=resp.provider,
            llm_cost_usd=None,
            hitl_status=HitlStatus.NOT_REQUIRED,
            linked_entity_type="research_subjects",
            linked_entity_id=(person or subject).id if about_person else subject.id,
            prompt_version=version,
            model_name=resp.model,
            input_hash=hashlib.sha256(
                json.dumps(
                    skill_research.summary_input(brief), default=str, sort_keys=True
                ).encode()
            ).hexdigest(),
        )
        self.session.add(decision)
        await self.session.flush()
        return {"text": text, "decision_id": decision.id, "prompt_version": version}


    async def use_this(
        self, kind: str, record_id: uuid.UUID, fact_id: uuid.UUID, *, replace: bool = False
    ) -> dict[str, Any]:
        store = ResearchService(self.session, self.actor)
        await store._require_enabled()
        record, subject = await self._gate(store, kind, record_id)
        if kind == "leads" and record.account_id is not None:
            raise Validation(
                "This lead is against an account: copy a value from the account's brief."
            )
        fact = (
            await self.session.execute(
                select(ResearchFact)
                .where(ResearchFact.org_id == self.org_id)
                .where(ResearchFact.id == fact_id)
                .where(ResearchFact.subject_id == subject.id)
            )
        ).scalar_one_or_none()
        if fact is None or subject.last_run_id is None or fact.run_id != subject.last_run_id:
            raise Conflict("This value was superseded by a newer check; reload the brief.")
        staffing = getattr(record, "division", None) == "staffing" and kind == "accounts"
        if fact.field not in research_rules.use_this_fields(
            kind, getattr(record, "division", None)
        ):
            raise Validation(f"'{fact.field}' has no field on the record to copy it to.")

        values, extra = (
            await self._staffing_account_values(fact) if staffing
            else await self._account_values(fact)
        )
        if kind == "leads":
            values = {_LEAD_COLUMN[c]: v for c, v in values.items()}
        prior = {c: _plain(getattr(record, c, None)) for c in values}
        if staffing and not replace:
            changed = {
                c: prior[c] for c, v in values.items()
                if prior[c] not in (None, "") and str(prior[c]) != str(_plain(v))
            }
            if changed:
                async def shown(col: str, v: Any) -> str:
                    if col == "industry_type_id":
                        return await self._industry_name(uuid.UUID(str(v))) or str(v)
                    return str(v)

                current = [await shown(c, prior[c]) for c in values if prior[c] not in (None, "")]
                new = [await shown(c, _plain(v)) for c, v in values.items() if v not in (None, "")]
                raise UseThisNeedsConfirm(
                    field=fact.field, current=", ".join(current), new=", ".join(new),
                    source_url=fact.source_url,
                )
        if kind == "leads":
            from src.services.lead_service import LeadService

            await LeadService(self.session, self.actor).update(record.id, **values)
        else:
            from src.schemas.account import AccountUpdate
            from src.services.account_service import AccountService

            await AccountService(self.session, self.actor).update(
                record.id, AccountUpdate(**values)
            )
        await self.write_audit(
            action="research.fact_used",
            entity_type=kind,
            entity_id=record_id,
            context={
                "field": fact.field,
                "fact_id": str(fact.id),
                "run_id": str(fact.run_id),
                "source_url": fact.source_url,
                "prior": prior,
                "new": {c: _plain(v) for c, v in values.items()},
                **extra,
            },
        )
        return {
            "field": fact.field,
            "value": fact.value,
            "record": (
                await self._lead_response(record.id)
                if kind == "leads"
                else await self._account_response(record.id)
            ),
        }

    async def _staffing_account_values(
        self, fact: ResearchFact
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        if fact.field == "headquarters":
            split = research_rules.split_headquarters(fact.value)
            if split is None:
                raise Validation("That headquarters can't be read as a city and state.")
            city, state = split
            if city is None:
                return {"address_state": state}, {}
            return {"address_city": city, "address_state": state}, {}
        if fact.field == "phone":
            return {"phone": fact.value.strip()[:50]}, {}
        if fact.field in ("industry", "website"):
            return await self._account_values(fact)
        raise Validation(f"'{fact.field}' has no field on a Talent Solutions account.")

    async def _account_values(self, fact: ResearchFact) -> tuple[dict[str, Any], dict[str, Any]]:
        field = fact.field
        if field == "industry":
            from src.services.industry_type_resolver import resolve_industry_type_id

            type_id = await resolve_industry_type_id(self.session, fact.value)
            if type_id is None:
                raise Validation("That industry is blank.")
            return {"industry_type_id": type_id}, {}
        if field == "staff":
            if fact.value_number is None:
                raise Validation("That value has no number to copy.")
            return {"employee_count": int(fact.value_number)}, {}
        if field == "revenue":
            if fact.value_number is None:
                raise Validation("That value has no number to copy.")
            from src.services.fx_rate_service import FxRateService

            currency = (fact.currency or "USD").upper()
            usd, indicative = await FxRateService(self.session, self.actor).convert(
                amount=fact.value_number, from_currency=currency, to_currency="USD"
            )
            rate = (usd / fact.value_number) if fact.value_number else Decimal(0)
            return (
                {
                    "public_revenue_usd": usd,
                    "revenue_band": research_rules.revenue_band_for(usd),
                },
                {
                    "fx_rate": str(rate.quantize(Decimal("0.000001"))),
                    "fx_from": currency,
                    "fx_indicative": bool(indicative),
                },
            )
        if field == "headquarters":
            parts = fact.value_json if isinstance(fact.value_json, dict) else {}
            city, country = parts.get("city"), parts.get("country")
            if not city and not country:
                raise Validation("That value has no city or country to copy.")
            out: dict[str, Any] = {}
            if city:
                out["address_city"] = city
            if country:
                out["country"] = country
            return out, {}
        if field in ("website", "ownership"):
            return {field: fact.value}, {}
        raise Validation(f"'{field}' has no field on the record to copy it to.")

    async def _account_response(self, account_id: uuid.UUID) -> dict[str, Any]:
        from src.routers.accounts import _resolve_aggregates, _to_response
        from src.services.account_service import AccountService

        account = await AccountService(self.session, self.actor).get(account_id)
        aggregates = await _resolve_aggregates(self.session, [account], self.org_id)
        return _to_response(account, aggregates.get(account.id)).model_dump(mode="json")

    async def _lead_response(self, lead_id: uuid.UUID) -> dict[str, Any]:
        from src.routers.leads import _to_response_enriched
        from src.services.lead_service import LeadService

        lead = await LeadService(self.session, self.actor).get(lead_id)
        return (await _to_response_enriched(self.session, lead)).model_dump(mode="json")

    async def set_competitors(
        self, kind: str, record_id: uuid.UUID, names: Sequence[str]
    ) -> list[dict[str, Any]]:
        store = ResearchService(self.session, self.actor)
        await store._require_enabled()
        _, subject = await self._gate(store, kind, record_id)
        wanted: dict[str, str] = {}
        for raw in names:
            name = " ".join((raw or "").split())[:255]
            key = research_rules.normalize_name(name) if name else ""
            if key and key != subject.normalized_name:
                wanted.setdefault(key, name)

        rows = (
            await self.session.execute(
                select(ResearchCompetitor, ResearchSubject)
                .join(
                    ResearchSubject,
                    ResearchSubject.id == ResearchCompetitor.competitor_subject_id,
                )
                .where(ResearchCompetitor.org_id == self.org_id)
                .where(ResearchSubject.org_id == self.org_id)
                .where(ResearchCompetitor.subject_id == subject.id)
            )
        ).all()
        by_key = {other.normalized_name: (link, other) for link, other in rows}
        added: list[str] = []
        removed: list[str] = []
        for key, name in wanted.items():
            if key in by_key:
                link, _ = by_key[key]
                if link.removed_by_user:
                    link.removed_by_user = False
                    link.added_by = "user"
                    added.append(name)
                continue
            other = (
                await self.session.execute(
                    select(ResearchSubject)
                    .where(ResearchSubject.org_id == self.org_id)
                    .where(ResearchSubject.kind == "company")
                    .where(ResearchSubject.id != subject.id)
                    .where(ResearchSubject.normalized_name == key)
                    .order_by(ResearchSubject.created_at)
                    .limit(1)
                )
            ).scalar_one_or_none()
            if other is None:
                other = ResearchSubject(
                    org_id=self.org_id, kind="company", display_name=name,
                    normalized_name=key, origin="competitor",
                    company_subject_id=subject.id,
                )
                self.session.add(other)
                await self.session.flush()
            self.session.add(
                ResearchCompetitor(
                    org_id=self.org_id, subject_id=subject.id,
                    competitor_subject_id=other.id, added_by="user",
                )
            )
            added.append(name)
        for key, (link, other) in by_key.items():
            if key not in wanted and not link.removed_by_user:
                link.removed_by_user = True
                removed.append(other.display_name)
        await self.session.flush()
        await self.write_audit(
            action="research.competitors_edited",
            entity_type=kind,
            entity_id=record_id,
            context={"added": added, "removed": removed},
        )
        return await self._competitor_list(subject.id)

    async def _competitor_list(self, subject_id: uuid.UUID) -> list[dict[str, Any]]:
        rows = (
            await self.session.execute(
                select(ResearchCompetitor, ResearchSubject)
                .join(
                    ResearchSubject,
                    ResearchSubject.id == ResearchCompetitor.competitor_subject_id,
                )
                .where(ResearchCompetitor.org_id == self.org_id)
                .where(ResearchSubject.org_id == self.org_id)
                .where(ResearchCompetitor.subject_id == subject_id)
                .where(ResearchCompetitor.removed_by_user.is_(False))
                .order_by(ResearchCompetitor.created_at, ResearchSubject.display_name)
            )
        ).all()
        return [
            {"subject_id": o.id, "name": o.display_name, "added_by": link.added_by}
            for link, o in rows
        ]

    async def _gate(
        self, store: ResearchService, kind: str, record_id: uuid.UUID
    ) -> tuple[Any, ResearchSubject]:
        _check_kind(kind)
        record, company, _ = await store.record_subjects(kind, record_id, create=True)
        if company is None:
            raise Validation("This record names no company.")
        return record, company


    async def _latest_or_queue(
        self, store: ResearchService, subject: ResearchSubject | None
    ) -> ResearchRun | None:
        if subject is None:
            return None
        latest = await store.latest_run(subject.id)
        if latest is None:
            latest = await store.enqueue_run(subject.id, trigger="opened")
        return latest

    async def _account_of(self, kind: str, record: Any) -> Account | None:
        if kind == "accounts":
            return record
        if record.account_id is None:
            return None
        return (
            await self.session.execute(
                select(Account)
                .where(Account.org_id == self.org_id)
                .where(Account.id == record.account_id)
            )
        ).scalar_one_or_none()

    async def _company_record(
        self, store: ResearchService, kind: str, record: Any, account: Account | None
    ) -> tuple[dict[str, Any], dict[str, str], frozenset[str]]:
        if account is not None:
            writable = (
                research_rules.use_this_fields("accounts", account.division)
                if kind == "accounts" else frozenset()
            )
            return (
                await self._record_fields(account),
                await store.typed_by(
                    "accounts", account.id,
                    STAFFING_ACCOUNT_FIELDS if account.division == "staffing" else ACCOUNT_FIELDS,
                ),
                writable,
            )
        if kind == "leads":
            return (
                await self._lead_fields(record),
                await store.typed_by("leads", record.id, LEAD_FIELDS),
                research_rules.USE_THIS_FIELDS["leads"],
            )
        return {}, {}, frozenset()

    async def _lead_fields(self, lead: Any) -> dict[str, Any]:
        hq = ", ".join(p for p in (lead.company_city, lead.company_country) if p) or None
        return {
            "industry": await self._industry_name(lead.company_industry_type_id),
            "staff": lead.company_employee_count,
            "headquarters": hq,
            "website": lead.company_website,
        }

    async def _industry_name(self, type_id: uuid.UUID | None) -> str | None:
        if type_id is None:
            return None
        return (
            await self.session.execute(select(IndustryType.name).where(IndustryType.id == type_id))
        ).scalar_one_or_none()

    async def _header(
        self, kind: str, record: Any, company_name: str | None, account: Account | None
    ) -> dict[str, Any]:
        if kind == "accounts":
            name, status = record.name, record.account_status.value
        elif kind == "leads":
            name = _person(record.contact_first_name, record.contact_last_name) or record.subject
            status = record.status.value
        else:
            name = _person(record.first_name, record.last_name) or record.email or ""
            status = None
        return {
            "id": record.id,
            "name": name,
            "status": status,
            "owner": await self._user_name(record.owner_user_id),
            "company": company_name,
            "account_id": account.id if account is not None else None,
        }

    async def _contact_names(self, account_id: uuid.UUID) -> list[str]:
        from src.models.contact import Contact

        rows = (
            await self.session.execute(
                select(Contact.first_name, Contact.last_name)
                .where(Contact.org_id == self.org_id)
                .where(Contact.account_id == account_id)
                .where(Contact.is_deleted.is_(False))
            )
        ).all()
        return [_person(f, last) for f, last in rows]

    async def _contact_so_far(self, kind: str, record_id: uuid.UUID) -> dict[str, Any]:
        from src.services.activity_service import ActivityService

        key = "lead_id" if kind == "leads" else "contact_id"
        rows, total = await ActivityService(self.session, self.actor).list(
            **{key: record_id}, limit=research_rules.CONTACT_SO_FAR_LAST
        )
        return {"count": total, "last": [_activity_view(a) for a in rows]}


    async def _run(self, run_id: uuid.UUID | None) -> ResearchRun | None:
        if run_id is None:
            return None
        return (
            await self.session.execute(
                select(ResearchRun)
                .where(ResearchRun.org_id == self.org_id)
                .where(ResearchRun.id == run_id)
            )
        ).scalar_one_or_none()

    async def _facts(self, subject_id: uuid.UUID) -> dict[str, FactView]:
        rows = (
            await self.session.execute(
                select(ResearchFact)
                .where(ResearchFact.org_id == self.org_id)
                .where(ResearchFact.subject_id == subject_id)
            )
        ).scalars()
        return {r.field: _fact_view(r) for r in rows}

    async def _competitors(
        self, store: ResearchService, subject: ResearchSubject
    ) -> tuple[list[dict[str, Any]], list[ItemView]]:
        links = (
            await self.session.execute(
                select(ResearchCompetitor, ResearchSubject)
                .join(
                    ResearchSubject,
                    ResearchSubject.id == ResearchCompetitor.competitor_subject_id,
                )
                .where(ResearchCompetitor.org_id == self.org_id)
                .where(ResearchSubject.org_id == self.org_id)
                .where(ResearchCompetitor.subject_id == subject.id)
                .where(ResearchCompetitor.removed_by_user.is_(False))
                .order_by(ResearchCompetitor.created_at, ResearchSubject.display_name)
            )
        ).all()
        out: list[dict[str, Any]] = []
        every: list[ItemView] = []
        for link, other in links:
            latest, _ = await store.item_page(
                other.id, offset=0, limit=COMPETITOR_LATEST, subject_name=other.display_name
            )
            every.extend(latest)
            out.append(
                {
                    "subject_id": other.id,
                    "name": other.display_name,
                    "snapshot": link.snapshot,
                    "source": (
                        {
                            "title": link.source_title,
                            "url": link.source_url,
                            "quote": link.quote,
                            "published_at": link.published_at,
                            "date_basis": link.date_basis,
                        }
                        if link.source_url
                        else None
                    ),
                    "latest": [item_dict(v) for v in latest],
                }
            )
        return out, every

    async def _people_known(self, account_id: uuid.UUID) -> list[dict[str, Any]]:
        from src.services.contact_service import ContactService

        contacts = ContactService(self.session, self.actor)
        rows, _ = await contacts.list(account_id=account_id, limit=PEOPLE_KNOWN_LIMIT)
        out = []
        for row in rows:
            health = await contacts.relationship_health(row["id"])
            name = " ".join(p for p in (row.get("first_name"), row.get("last_name")) if p)
            out.append(
                {
                    "contact_id": row["id"],
                    "name": name or row.get("email") or "",
                    "title": row.get("title"),
                    "relationship": health["band"],
                    "last_contact": health["last_interaction_at"],
                }
            )
        return out

    async def _reason(
        self, done: ResearchRun | None, subject_id: uuid.UUID
    ) -> research_rules.ReasonView | None:
        if done is None or done.agent_decision_id is None:
            return None
        output = (
            await self.session.execute(
                select(AgentDecision.output)
                .where(AgentDecision.org_id == self.org_id)
                .where(AgentDecision.id == done.agent_decision_id)
            )
        ).scalar_one_or_none() or {}
        headlines = dict(
            (
                await self.session.execute(
                    select(ResearchItem.fingerprint, ResearchItem.headline)
                    .where(ResearchItem.org_id == self.org_id)
                    .where(ResearchItem.subject_id == subject_id)
                )
            ).tuples().all()
        )
        return research_rules.reason_view(
            output.get("reason_for_conversation"),
            note_refs=(),
            item_fingerprints=headlines.keys(),
            item_headlines=headlines,
        )

    async def _record_fields(self, account: Account) -> dict[str, Any]:
        industry = await self._industry_name(account.industry_type_id)
        revenue: Any = account.public_revenue_usd
        if revenue is None and account.revenue_band is not None:
            revenue = account.revenue_band
        hq_parts = (
            (account.address_city, account.address_state)
            if account.division == "staffing"
            else (account.address_city, account.country)
        )
        hq = ", ".join(p for p in hq_parts if p) or None
        return {
            "industry": industry,
            "staff": account.employee_count,
            "revenue": revenue,
            "headquarters": hq,
            "phone": account.phone,
            "website": account.website,
            "ownership": account.ownership,
            "sites": None,
            "leadership": None,
            "with_us": _STATUS_LABELS.get(account.account_status.value),
        }

    async def _researched(
        self,
        runs: Sequence[ResearchRun],
        subject_id: uuid.UUID | None,
        company_name: str | None,
    ) -> dict[str, Any] | None:
        if not runs or subject_id is None:
            return None
        services = (
            await self.session.execute(
                select(ResearchCost.service)
                .where(ResearchCost.org_id == self.org_id)
                .where(ResearchCost.run_id.in_([r.id for r in runs]))
                .distinct()
            )
        ).scalars().all()
        first = runs[0]
        line = research_rules.researched_line(
            run_id=first.id,
            trigger=first.trigger,
            finished_at=first.finished_at,
            services=sorted(services, key=_service_order),
            sources_count=sum(r.sources_count for r in runs),
            spend_by_service=await ResearchLedgerService(
                self.session, self.actor
            ).spend_line_for(subject_id),
            counts_toward=COUNTS_TOWARD,
        )
        line["counts_toward"] = company_name
        return line

    async def _capped(self, subject_id: uuid.UUID) -> dict[str, str] | None:
        try:
            await ResearchLedgerService(self.session, self.actor).assert_can_spend(subject_id)
        except ResearchCapped as exc:
            return {"scope": exc.scope, "message": exc.message}
        return None

    async def _user_name(self, user_id: uuid.UUID | None) -> str | None:
        if user_id is None:
            return None
        user = (
            await self.session.execute(
                select(User).where(User.org_id == self.org_id).where(User.id == user_id)
            )
        ).scalar_one_or_none()
        return user.full_name if user is not None else None


def _person(first: str | None, last: str | None) -> str:
    return " ".join(" ".join(p for p in (first, last) if p and p.strip()).split())


def _plain(value: Any) -> Any:
    if value is None or isinstance(value, bool | int | str):
        return value
    return getattr(value, "value", None) if hasattr(value, "value") else str(value)
