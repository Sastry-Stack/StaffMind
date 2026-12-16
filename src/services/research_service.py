"""Research subjects, runs, and the Researcher's stored work product.

Everything the runner persists goes through here: facts (replaced per run),
news items (one row per story, merged by fingerprint through
`research_rules.merge_item`) and competitor links (upserted; a link the user
removed is never brought back by research). Every query filters `org_id`.
Research never writes to a business record.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime
from typing import Any
from urllib.parse import unquote, urlsplit

import structlog
from sqlalchemy import and_, case, delete, func, or_, select
from sqlalchemy.dialects.postgresql import insert

from src.core.division import research_open
from src.core.exceptions import NotFound, PermissionDenied, Validation
from src.models.account import Account, AccountStatus
from src.models.audit_log import AuditLog
from src.models.contact import Contact
from src.models.lead import Lead
from src.models.research import (
    ResearchCompetitor,
    ResearchFact,
    ResearchItem,
    ResearchRun,
    ResearchSubject,
    ResearchView,
)
from src.models.user import User
from src.services import research_rules
from src.services.base import TenantScopedService
from src.services.research_rules import FactCandidate, ItemCandidate, ItemView, SourceView

log = structlog.get_logger(__name__)

#: The records a brief belongs to.
BRIEF_KINDS = ("accounts", "leads", "contacts")


@dataclass(frozen=True)
class CompetitorCandidate:
    """A competitor the pages name, admitted with the citation that names it."""

    name: str
    website_domain: str | None
    snapshot: str | None
    cited: FactCandidate


def _as_candidate(row: ResearchItem) -> ItemCandidate:
    return ItemCandidate(
        fingerprint=row.fingerprint,
        headline=row.headline,
        summary=row.summary,
        kind=row.kind,
        tone=row.tone,
        material=row.material,
        source_title=row.source_title,
        source_url=row.source_url,
        quote=row.quote,
        published_at=row.published_at,
        retrieved_at=row.retrieved_at,
        service=row.service,
        source_count=row.source_count,
        extra_sources=tuple(row.extra_sources or ()),
        company_confirmed=row.company_confirmed,
    )


_ITEM_FIELDS = (
    "headline", "summary", "kind", "tone", "material", "source_title", "source_url",
    "quote", "published_at", "retrieved_at", "service", "source_count",
    "company_confirmed",
)


class ResearchService(TenantScopedService):
    async def _enabled(self) -> bool:
        return self._on(await self._settings())

    def _on(self, settings) -> bool:
        """The org's switch AND a division research is open to (Staffing only,
        for now — `core/division.RESEARCH_DIVISIONS`). Every gate in research
        reads this, so a Services request finds every research route a 404 and
        no trigger fires, exactly as if the switch were off."""
        return bool(settings.research_enabled) and research_open(self.division)

    async def _settings(self):
        from src.services.org_settings_service import OrgSettingsService

        return await OrgSettingsService(self.session, self.actor).get_settings()

    async def _person_enabled(self) -> bool:
        """Person research: its own switch, read only when research is on."""
        settings = await self._settings()
        return self._on(settings) and settings.person_research_enabled

    async def enqueue_run(self, subject_id: uuid.UUID, *, trigger: str) -> ResearchRun:
        """Queue a run: a `queued` row now, the Celery task after.

        A dead broker never blocks the caller (the `reassess_deal` pattern); the
        row stays `queued` and the screen says so.
        """
        from src.agents.skill_research import PROMPT_VERSION_COMPANY, PROMPT_VERSION_PERSON

        subject = (
            await self.session.execute(
                select(ResearchSubject)
                .where(ResearchSubject.org_id == self.org_id)
                .where(ResearchSubject.id == subject_id)
            )
        ).scalar_one_or_none()
        if subject is None:
            raise NotFound("Research subject not found.")
        run = ResearchRun(
            org_id=self.org_id, subject_id=subject.id,
            company_subject_id=subject.company_subject_id,
            subject_kind=subject.kind,
            # A person's name is never kept on a run: the run outlives the person.
            subject_label=subject.display_name if subject.kind == "company" else None,
            trigger=trigger, status="queued",
            prompt_version=(
                PROMPT_VERSION_PERSON if subject.kind == "person" else PROMPT_VERSION_COMPANY
            ),
            model_name="pending",
        )
        self.session.add(run)
        await self.session.flush()
        try:
            from src.jobs.tasks import research_run

            research_run.delay(str(self.org_id), str(subject.id), trigger, str(run.id))
        except Exception as exc:
            log.warning("research.enqueue_failed", run=str(run.id), error=str(exc))
        return run

    async def on_account_created(self, account: Account) -> None:
        """A new account is researched once, when the org has switched research on.

        A followed-only company with its website (or, without a conflicting
        website, its name) becomes the account's subject instead of a second
        one: its runs, facts, items and spend come with it, and it is not
        researched again."""
        if not await self._enabled():
            return
        subject = await self.subject_for("accounts", account.id)
        if subject is None:
            subject = await self._join_followed_company(account)
        if subject is None:
            subject = await self.subject_for("accounts", account.id, create=True)
        await self._run_if_never(subject, trigger="added")

    async def on_contact_created(self, contact: Contact) -> None:
        """A new contact is researched once, with its company, when both the
        research switch and the person research switch are on. A followed-only
        person with the contact's LinkedIn page, or their name at the contact's
        company, becomes the contact's subject instead of a second one."""
        if not await self._person_enabled():
            return
        subject = await self.subject_for("contacts", contact.id)
        if subject is None:
            subject = await self._join_followed_person(contact)
        if subject is None:
            subject = await self.subject_for("contacts", contact.id, create=True)
        await self._run_if_never(subject, trigger="added")

    async def on_lead_converted(self, lead: Lead, *, new_contact_id: uuid.UUID | None) -> None:
        """Carry a converted lead's research onto its account and contact, so the
        company is not researched (and paid for) twice (Ruling R11).

        The lead's company subject becomes the account's — unless the account
        already has its own, which is kept (one subject per account) while the
        lead's goes with the lead. The lead's person becomes the contact the
        conversion created. Bookkeeping only: nothing is researched, so it runs
        whatever the switch says (a later switch-on must not find duplicates).
        """
        if lead.account_id is None:
            return
        company = await self.subject_for("accounts", lead.account_id)
        lead_company = await self._lead_keyed(lead.id, "company")
        if company is None and lead_company is not None and lead_company.account_id is None:
            # The lead_id is cleared: a purge of the converted lead must not take
            # the account's research with it.
            lead_company.account_id, lead_company.lead_id = lead.account_id, None
            company = lead_company
            await self._audit_joined(lead_company, account_id=lead.account_id, lead_id=lead.id)
        person = await self._lead_keyed(lead.id, "person")
        if person is not None:
            if company is not None:
                person.company_subject_id = company.id
            contact_free = (
                new_contact_id is not None
                and await self.subject_for("contacts", new_contact_id) is None
            )
            if contact_free:
                person.contact_id, person.lead_id = new_contact_id, None
                await self._audit_joined(person, contact_id=new_contact_id, lead_id=lead.id)
        await self.session.flush()

    async def _lead_keyed(self, lead_id: uuid.UUID, kind: str) -> ResearchSubject | None:
        return (
            await self.session.execute(
                select(ResearchSubject)
                .where(ResearchSubject.org_id == self.org_id)
                .where(ResearchSubject.lead_id == lead_id)
                .where(ResearchSubject.kind == kind)
            )
        ).scalar_one_or_none()

    async def _run_if_never(self, subject: ResearchSubject, *, trigger: str) -> None:
        """Queue a run unless the subject was researched (or queued) before —
        a joined subject brings its research with it."""
        if await self.latest_run(subject.id) is None:
            await self.enqueue_run(subject.id, trigger=trigger)

    def _followed_only(self, kind: str):
        return (
            select(ResearchSubject)
            .where(ResearchSubject.org_id == self.org_id)
            .where(ResearchSubject.kind == kind)
            .where(ResearchSubject.origin == "followed")
            .where(ResearchSubject.account_id.is_(None))
            .where(ResearchSubject.lead_id.is_(None))
            .where(ResearchSubject.contact_id.is_(None))
        )

    async def _join_followed_company(self, account: Account) -> ResearchSubject | None:
        domain = research_rules.normalize_domain(account.website)
        name = research_rules.normalize_name(account.name)
        same_name = ResearchSubject.normalized_name == name
        if domain:
            # A name match with a different website is a different company.
            same_name = and_(
                same_name,
                or_(
                    ResearchSubject.website_domain.is_(None),
                    ResearchSubject.website_domain == domain,
                ),
            )
        stmt = self._followed_only("company").where(
            or_(ResearchSubject.website_domain == domain, same_name) if domain else same_name
        )
        order = [ResearchSubject.created_at, ResearchSubject.id]
        if domain:
            order.insert(0, case((ResearchSubject.website_domain == domain, 0), else_=1))
        subject = (await self.session.execute(stmt.order_by(*order).limit(1))).scalar_one_or_none()
        if subject is None:
            return None
        await self._attach_company(subject, account)
        return subject

    async def _attach_company(self, subject: ResearchSubject, account: Account) -> None:
        """Make a followed-only company the account's subject."""
        subject.account_id = account.id
        # Its own company now (a once-competitor no longer rolls up under another).
        subject.company_subject_id = None
        subject.display_name = account.name[:255]
        subject.normalized_name = research_rules.normalize_name(account.name)
        subject.website_domain = (
            research_rules.normalize_domain(account.website) or subject.website_domain
        )
        await self.session.flush()
        await self._audit_joined(subject, account_id=account.id)

    async def _join_followed_person(self, contact: Contact) -> ResearchSubject | None:
        linkedin = linkedin_profile(contact.linkedin_url)
        name = _person_name(contact.first_name, contact.last_name)
        company = (
            await self.subject_for("accounts", contact.account_id)
            if contact.account_id is not None
            else None
        )
        match = []
        if linkedin:
            match.append(ResearchSubject.linkedin_url == linkedin)
        if name and company is not None:
            same = and_(
                ResearchSubject.normalized_name == research_rules.normalize_name(name),
                ResearchSubject.company_subject_id == company.id,
            )
            if linkedin:
                same = and_(same, ResearchSubject.linkedin_url.is_(None))
            match.append(same)
        if not match:
            return None
        subject = (
            await self.session.execute(
                self._followed_only("person")
                .where(or_(*match))
                .order_by(ResearchSubject.created_at, ResearchSubject.id)
                .limit(1)
            )
        ).scalar_one_or_none()
        if subject is None:
            return None
        await self._attach_person(subject, contact, company)
        return subject

    async def _attach_person(
        self, subject: ResearchSubject, contact: Contact, company: ResearchSubject | None
    ) -> None:
        """Make a followed-only person the contact's subject, under its account's company."""
        name = _person_name(contact.first_name, contact.last_name)
        if company is None and contact.account_id is not None:
            company = await self.subject_for("accounts", contact.account_id, create=True)
        subject.contact_id = contact.id
        if name:
            subject.display_name = name
            subject.normalized_name = research_rules.normalize_name(name)
        if company is not None:
            subject.company_subject_id = company.id
        await self.session.flush()
        await self._audit_joined(subject, contact_id=contact.id)

    async def _audit_joined(self, subject: ResearchSubject, **ids: uuid.UUID) -> None:
        await self.write_audit(
            action="research.joined", entity_type="research_subjects", entity_id=subject.id,
            context={"kind": subject.kind, **{k: str(v) for k, v in ids.items()}},
        )

    # ── following ──

    async def follow(self, query: str) -> ResearchSubject:
        """Follow a company (name or website) or a person (LinkedIn page).

        An existing subject is matched by website, then company number, then
        name (a person by LinkedIn page); else a record of ours (an account by
        website or name, a contact by LinkedIn page) gets its subject; else a
        followed-only subject is made, to join the record when someone adds it.

        Only what this actor can open counts as a match: a record (or its
        subject) they cannot see is answered exactly as no match — a
        followed-only subject that never joins it — so following is not a way
        to learn what exists (R16). A name several companies share is not
        guessed at: the answer asks for the website (R17). A subject never
        researched is queued (`followed`)."""
        await self._require_enabled()
        target = parse_follow_query(query)
        if target.kind == "person" and not await self._person_enabled():
            raise Validation(
                "Person research is off, so people can't be followed. "
                "An admin can turn it on in Settings.",
                details={"field": "query"},
            )
        if target.kind == "company" and not (target.website_domain or target.company_number):
            subject = await self._match_by_name(target)
        else:
            subject = await self._match_subject(target)
            if subject is None:
                subject = await self._match_record(target)
        if subject is None:
            subject = ResearchSubject(
                org_id=self.org_id, kind=target.kind, display_name=target.display_name,
                normalized_name=research_rules.normalize_name(target.display_name),
                website_domain=target.website_domain, company_number=target.company_number,
                registry=target.registry,
                linkedin_url=target.linkedin_url, origin="followed",
            )
            self.session.add(subject)
        elif subject.origin == "competitor" and _record_of(subject) is None:
            # Hand-followed, a competitor is followed-only: it joins its account
            # when one is added. Its competitor links are untouched.
            subject.origin = "followed"
        subject.watch = True
        if subject.followed_by_user_id is None:
            subject.followed_by_user_id = self.actor.user_id
            subject.followed_at = datetime.now(UTC)
        await self.session.flush()
        await self.write_audit(
            action="research.followed", entity_type="research_subjects", entity_id=subject.id,
            context=(
                {"kind": "person", "record": _record_of(subject) is not None}
                if subject.kind == "person"
                else {
                    "kind": "company", "label": subject.display_name,
                    "record": _record_of(subject) is not None,
                }
            ),
        )
        await self._run_if_never(subject, trigger="followed")
        return subject

    async def _visible(self, subject: ResearchSubject) -> bool:
        try:
            await self._gate_followable(subject)
        except (NotFound, PermissionDenied):
            return False
        return True

    async def _opens_record(self, service_cls: Any, record_id: uuid.UUID) -> bool:
        try:
            await service_cls(self.session, self.actor).get(record_id)
        except (NotFound, PermissionDenied):
            return False
        return True

    async def _candidates(self, kind: str, key: Any) -> list[ResearchSubject]:
        """Subjects matching `key` that this actor can see; a record's own first."""
        rows = (
            await self.session.execute(
                select(ResearchSubject)
                .where(ResearchSubject.org_id == self.org_id)
                .where(ResearchSubject.kind == kind)
                .where(key)
                .order_by(
                    ResearchSubject.account_id.is_(None),
                    ResearchSubject.contact_id.is_(None),
                    ResearchSubject.created_at,
                    ResearchSubject.id,
                )
            )
        ).scalars().all()
        return [s for s in rows if await self._visible(s)]

    async def _match_subject(self, target: FollowTarget) -> ResearchSubject | None:
        """By LinkedIn page for a person; by website, then company number, for a company."""
        if target.kind == "person":
            keys = [ResearchSubject.linkedin_url == target.linkedin_url]
        else:
            keys = [
                *([ResearchSubject.website_domain == target.website_domain]
                  if target.website_domain else []),
                *([ResearchSubject.company_number == target.company_number]
                  if target.company_number else []),
            ]
        for key in keys:
            found = await self._candidates(target.kind, key)
            if found:
                return found[0]
        return None

    async def _match_by_name(self, target: FollowTarget) -> ResearchSubject | None:
        """A company typed by name: the one company of ours (subject or account)
        of that name this actor can see; several is a question, never a guess."""
        from src.services.account_service import AccountService

        name = research_rules.normalize_name(target.display_name)
        subjects = await self._candidates("company", ResearchSubject.normalized_name == name)
        accounts = [
            a
            for a in (
                await self.session.execute(
                    select(Account)
                    .where(Account.org_id == self.org_id)
                    .where(Account.is_deleted.is_(False))
                    .where(Account.normalized_name == name)
                )
            ).scalars().all()
            if await self._opens_record(AccountService, a.id)
        ]
        companies = {
            ("account", s.account_id) if s.account_id else ("subject", s.id) for s in subjects
        } | {("account", a.id) for a in accounts}
        if len(companies) > 1:
            raise Validation(
                f"Several companies are called {target.display_name}. "
                "Type the company's website to tell them apart.",
                details={"field": "query"},
            )
        if subjects:
            return subjects[0]
        if accounts:
            return await self.subject_for("accounts", accounts[0].id, create=True)
        return None

    async def _match_record(self, target: FollowTarget) -> ResearchSubject | None:
        """The one record of ours this target names that the actor can open
        (an account by website, a contact by LinkedIn page) — never a guess."""
        from src.services.account_service import AccountService
        from src.services.contact_service import ContactService

        if target.kind == "person":
            slug = target.linkedin_url.rsplit("/", 1)[-1]
            contacts = (
                await self.session.execute(
                    select(Contact)
                    .where(Contact.org_id == self.org_id)
                    .where(Contact.is_deleted.is_(False))
                    .where(func.lower(Contact.linkedin_url).contains(f"/in/{slug}"))
                )
            ).scalars().all()
            found = [
                c for c in contacts
                if linkedin_profile(c.linkedin_url) == target.linkedin_url
                and _person_name(c.first_name, c.last_name)
                and await self._opens_record(ContactService, c.id)
            ]
            if len(found) != 1:
                return None
            return await self.subject_for("contacts", found[0].id, create=True)
        if not target.website_domain:
            return None
        rows = (
            await self.session.execute(
                select(Account)
                .where(Account.org_id == self.org_id)
                .where(Account.is_deleted.is_(False))
                .where(func.lower(Account.website).contains(target.website_domain))
            )
        ).scalars().all()
        hits = [
            a for a in rows
            if research_rules.normalize_domain(a.website) == target.website_domain
            and await self._opens_record(AccountService, a.id)
        ]
        if len(hits) != 1:
            return None
        return await self.subject_for("accounts", hits[0].id, create=True)

    async def _gate_followable(self, subject: ResearchSubject) -> None:
        """A followed-only subject belongs to the org's Following; any other is
        visible to whoever can open a record it belongs to."""
        if subject.origin == "followed" and _record_of(subject) is None:
            return
        await self._gate_subject(subject)

    async def set_follow_competitors(self, subject_id: uuid.UUID, on: bool) -> ResearchSubject:
        """"Also competitors": watch the competitors research names for this company."""
        await self._require_enabled()
        subject = await self._subject(subject_id)
        await self._gate_followable(subject)
        if subject.kind != "company":
            raise Validation("Only a company has competitors to follow.")
        if subject.follow_competitors != on:
            subject.follow_competitors = on
            await self.session.flush()
            await self.write_audit(
                action="research.follow_competitors_changed",
                entity_type="research_subjects", entity_id=subject.id,
                context={"follow_competitors": on, "label": subject.display_name},
            )
        return subject

    async def join_subject(self, subject_id: uuid.UUID, kind: str, record_id: uuid.UUID) -> dict:
        """Join a followed-only subject to the record a person just made from it
        (Add as an account / Add as a contact, Ruling R22).

        The shared quick-create forms carry no website or LinkedIn page, so the
        create-time join may not recognise the subject; the page names it here.
        The record is read through its own service (Iron Rule 4: 404). When the
        create trigger already gave the record a subject of its own that has
        never started a run, that subject is replaced — its queued run is
        skipped, so one company or person is paid for once. Anything else is
        not joined, and says why in a plain sentence (no error).
        """
        from src.services.account_service import AccountService
        from src.services.contact_service import ContactService

        await self._require_enabled()
        wanted = {"accounts": "company", "contacts": "person"}.get(kind)
        if wanted is None:
            raise Validation("Only an account or a contact can be joined to what you follow.")
        record = await (AccountService if kind == "accounts" else ContactService)(
            self.session, self.actor
        ).get(record_id)
        subject = await self._subject(subject_id)
        if not await self._visible(subject):
            raise NotFound("Research subject not found.")

        def refused(reason: str) -> dict:
            return {"joined": False, "reason": reason, "subject": subject_dict(subject)}

        on_it = subject.account_id if kind == "accounts" else subject.contact_id
        if on_it == record_id:
            # The create-time join already recognised it: nothing left to do.
            return {"joined": True, "reason": None, "subject": subject_dict(subject)}
        if subject.origin != "followed" or _record_of(subject) is not None:
            return refused(f"{subject.display_name} is already on a record.")
        if subject.kind != wanted:
            return refused(
                f"{subject.display_name} is a {subject.kind}, so it joins "
                f"{'an account' if subject.kind == 'company' else 'a contact'}."
            )
        existing = await self.subject_for(kind, record_id)
        if existing is not None:
            if not await self._never_started(existing):
                return refused("That record already has research of its own, so the two stay apart.")
            await self._discard_fresh(existing)
        if subject.kind == "company":
            await self._attach_company(subject, record)
        else:
            company = (
                await self.subject_for("accounts", record.account_id)
                if record.account_id is not None else None
            )
            await self._attach_person(subject, record, company)
        if subject.kind == "company" or await self._person_enabled():
            await self._run_if_none_done(subject)
        return {"joined": True, "reason": None, "subject": subject_dict(subject)}

    async def _never_started(self, subject: ResearchSubject) -> bool:
        """A record's own subject made by the create trigger moments ago: no run
        ever left the queue, so nothing was spent or found on it."""
        if subject.origin != "record":
            return False
        started = (
            await self.session.execute(
                select(func.count())
                .select_from(ResearchRun)
                .where(ResearchRun.org_id == self.org_id)
                .where(ResearchRun.subject_id == subject.id)
                .where(ResearchRun.status != "queued")
            )
        ).scalar_one()
        return started == 0

    async def _discard_fresh(self, subject: ResearchSubject) -> None:
        """Drop a never-started record subject: its queued runs are skipped (the
        worker then finds no subject and does nothing) and the row goes."""
        for run in (
            await self.session.execute(
                select(ResearchRun)
                .where(ResearchRun.org_id == self.org_id)
                .where(ResearchRun.subject_id == subject.id)
            )
        ).scalars():
            run.status = "skipped"
            run.note = "Joined to a company or person already being followed."
            run.finished_at = datetime.now(UTC)
        await self.session.flush()
        await self.session.delete(subject)
        await self.session.flush()

    async def _run_if_none_done(self, subject: ResearchSubject) -> None:
        """Queue a run only when the subject has neither a finished run nor one
        already waiting: a joined subject brings its research with it."""
        has = (
            await self.session.execute(
                select(func.count())
                .select_from(ResearchRun)
                .where(ResearchRun.org_id == self.org_id)
                .where(ResearchRun.subject_id == subject.id)
                .where(ResearchRun.status.in_(("done", "queued", "running")))
            )
        ).scalar_one()
        if has == 0:
            await self.enqueue_run(subject.id, trigger="added")

    async def on_lead_created(self, lead: Lead) -> None:
        """A lead for a new company: the company is researched (its website is
        what tells two of the same name apart). A lead naming a person: the
        person too, under the person research switch. A lead against an account
        reuses the account's subject and does not research the account again."""
        settings = await self._settings()
        if not self._on(settings):
            return
        if lead.account_id is None and _lead_company_name(lead):
            company = await self.subject_for("leads", lead.id, create=True)
            await self.enqueue_run(company.id, trigger="added")
        if settings.person_research_enabled and _lead_person_name(lead):
            person = await self.subject_for("leads", lead.id, create=True, subject_kind="person")
            await self.enqueue_run(person.id, trigger="added")

    async def check_now(self, kind: str, record_id: uuid.UUID) -> ResearchRun:
        """"Check again now": the record's own service is the gate (cross-region is
        a 404). A lead or a contact checks its company and its person; the run
        returned is the company's when there is one."""
        from src.services.research_ledger_service import ResearchLedgerService

        if not await self._enabled():
            raise NotFound("Not found.")
        record, company, person = await self.record_subjects(kind, record_id, create=True)
        person_on = await self._person_enabled()
        subjects = [s for s in (company, person if person_on else None) if s is not None]
        if not subjects:
            # A person the record names is not made while person research is off.
            if not person_on and _names_a_person(kind, record):
                raise Validation("Person research is off.")
            raise Validation("This record names no company or person to research.")
        # A person's cost counts toward their company, so one check covers both.
        await ResearchLedgerService(self.session, self.actor).assert_can_spend(subjects[0].id)
        runs = [await self.enqueue_run(s.id, trigger="on_demand") for s in subjects]
        return runs[0]

    async def record_subjects(
        self, kind: str, record_id: uuid.UUID, *, create: bool = False
    ) -> tuple[Any, ResearchSubject | None, ResearchSubject | None]:
        """The record, read through its own service (the 404 gate: cross-org,
        cross-region), and its company and person subjects.

        An account is a company. A lead's company is the account's when it is
        against one, else its own (when it names one); its person is the one it
        names. A contact's company is its account's. A person subject is created
        only while person research is on.

        A lead's or contact's account is a foreign key, gated once here — before
        any subject is made — by the shared guard (org, region, partner overlay;
        ownership gates lists, not foreign keys, rule 6). Every caller (the
        brief, Check again now, the news, viewed marks) gets the same answer.
        """
        from src.services.account_service import AccountService
        from src.services.contact_service import ContactService
        from src.services.lead_service import LeadService

        if kind == "accounts":
            account = await AccountService(self.session, self.actor).get(record_id)
            return account, await self.subject_for(kind, account.id, create=create), None
        make_person = create and await self._person_enabled()
        if kind == "leads":
            lead = await LeadService(self.session, self.actor).get(
                record_id, include_terminal=True
            )
            await self._assert_company_visible(lead.account_id)
            company = (
                await self.subject_for(kind, lead.id, create=create)
                if lead.account_id is not None or _lead_company_name(lead)
                else None
            )
            person = (
                await self.subject_for(kind, lead.id, create=make_person, subject_kind="person")
                if _lead_person_name(lead)
                else None
            )
            return lead, company, person
        if kind == "contacts":
            contact = await ContactService(self.session, self.actor).get(record_id)
            await self._assert_company_visible(contact.account_id)
            company = (
                await self.subject_for("accounts", contact.account_id, create=create)
                if contact.account_id is not None
                else None
            )
            person = (
                await self.subject_for(kind, contact.id, create=make_person)
                if _person_name(contact.first_name, contact.last_name)
                else None
            )
            return contact, company, person
        raise Validation(f"Unknown brief kind '{kind}'.", details={"allowed": list(BRIEF_KINDS)})

    async def _assert_company_visible(self, account_id: uuid.UUID | None) -> None:
        """The record's account, through the shared FK guard; out of scope reads
        as a 404 here (it is a read, and a 403 would confirm the account exists)."""
        if account_id is None:
            return
        try:
            await self.assert_account_visible(account_id)
        except PermissionDenied as exc:
            raise NotFound("Account not found.") from exc

    async def in_common_customers(self, company_subject_id: uuid.UUID) -> list[dict[str, Any]]:
        """Our active customers that research names as this company's customers,
        matched to our accounts by dedup name or website — what our records can
        prove, nothing more. Scoped like any account read."""
        fact = (
            await self.session.execute(
                select(ResearchFact)
                .where(ResearchFact.org_id == self.org_id)
                .where(ResearchFact.subject_id == company_subject_id)
                .where(ResearchFact.field == "customers")
            )
        ).scalar_one_or_none()
        if fact is None:
            return []
        refs = research_rules.customer_refs(fact.value, fact.value_json)
        names = {n for n, _ in refs if n}
        domains = {d for _, d in refs if d}
        if not names and not domains:
            return []
        match = []
        if names:
            match.append(Account.normalized_name.in_(names))
        match.extend(func.lower(Account.website).contains(d) for d in domains)
        stmt = (
            select(Account)
            .where(Account.org_id == self.org_id)
            .where(Account.is_deleted.is_(False))
            .where(Account.account_status == AccountStatus.ACTIVE_CUSTOMER)
            .where(or_(*match))
            .order_by(Account.name, Account.id)
        )
        stmt = self.apply_region_scope(stmt, Account.region_id)
        stmt = self.apply_ownership_scope(stmt, Account.owner_user_id)
        stmt = await self.apply_restricted_partner_scope(stmt, Account.id)
        rows = (await self.session.execute(stmt)).scalars().all()
        return [
            {"account_id": a.id, "name": a.name}
            for a in rows
            # `contains` narrowed the domains in SQL; the host must match exactly.
            if a.normalized_name in names or research_rules.normalize_domain(a.website) in domains
        ]

    async def subject_for(
        self,
        kind: str,
        record_id: uuid.UUID,
        *,
        create: bool = False,
        subject_kind: str = "company",
    ) -> ResearchSubject | None:
        """The research subject of a record; created on first use when `create`.

        An account has a company; a contact is a person (whose company is their
        account's); a lead has up to two — its company (`subject_kind="company"`:
        the account's when the lead is against one, else keyed by the lead) and
        the person it names (`subject_kind="person"`).
        """
        if kind == "contacts":
            return await self._contact_subject(record_id, create=create)
        if kind == "leads":
            return await self._lead_subject(record_id, create=create, subject_kind=subject_kind)
        if kind != "accounts":
            raise Validation("Research covers accounts, contacts and leads.")
        subject = (
            await self.session.execute(
                select(ResearchSubject)
                .where(ResearchSubject.org_id == self.org_id)
                .where(ResearchSubject.account_id == record_id)
            )
        ).scalar_one_or_none()
        if subject is not None or not create:
            return subject
        account = (
            await self.session.execute(
                select(Account).where(Account.org_id == self.org_id).where(Account.id == record_id)
            )
        ).scalar_one_or_none()
        if account is None:
            raise NotFound("Account not found.")
        subject = ResearchSubject(
            org_id=self.org_id,
            kind="company",
            display_name=account.name,
            normalized_name=research_rules.normalize_name(account.name),
            website_domain=research_rules.normalize_domain(account.website),
            account_id=account.id,
            origin="record",
        )
        self.session.add(subject)
        await self.session.flush()
        return subject

    async def _contact_subject(
        self, contact_id: uuid.UUID, *, create: bool
    ) -> ResearchSubject | None:
        subject = (
            await self.session.execute(
                select(ResearchSubject)
                .where(ResearchSubject.org_id == self.org_id)
                .where(ResearchSubject.contact_id == contact_id)
            )
        ).scalar_one_or_none()
        if subject is not None or not create:
            return subject
        contact = (
            await self.session.execute(
                select(Contact).where(Contact.org_id == self.org_id).where(Contact.id == contact_id)
            )
        ).scalar_one_or_none()
        if contact is None:
            raise NotFound("Contact not found.")
        name = _person_name(contact.first_name, contact.last_name)
        if not name:
            raise Validation("A contact needs a name to be researched.")
        company = (
            await self.subject_for("accounts", contact.account_id, create=True)
            if contact.account_id
            else None
        )
        return await self._new_person(name, company, contact_id=contact.id)

    async def _lead_subject(
        self, lead_id: uuid.UUID, *, create: bool, subject_kind: str
    ) -> ResearchSubject | None:
        if subject_kind not in ("company", "person"):
            raise Validation("A lead's research is its company or its person.")
        lead = (
            await self.session.execute(
                select(Lead).where(Lead.org_id == self.org_id).where(Lead.id == lead_id)
            )
        ).scalar_one_or_none()
        if lead is None:
            raise NotFound("Lead not found.")
        if subject_kind == "company" and lead.account_id is not None:
            return await self.subject_for("accounts", lead.account_id, create=create)
        subject = (
            await self.session.execute(
                select(ResearchSubject)
                .where(ResearchSubject.org_id == self.org_id)
                .where(ResearchSubject.lead_id == lead_id)
                .where(ResearchSubject.kind == subject_kind)
            )
        ).scalar_one_or_none()
        if subject is not None or not create:
            return subject
        if subject_kind == "person":
            name = _lead_person_name(lead)
            if not name:
                raise Validation("This lead names no person to research.")
            company = None
            if lead.account_id is not None or _lead_company_name(lead):
                company = await self._lead_subject(lead_id, create=True, subject_kind="company")
            return await self._new_person(name, company, lead_id=lead.id)
        name = _lead_company_name(lead)
        if not name:
            raise Validation("This lead names no company to research.")
        subject = ResearchSubject(
            org_id=self.org_id,
            kind="company",
            display_name=name,
            normalized_name=research_rules.normalize_name(name),
            # The lead's website is what tells two companies of one name apart.
            website_domain=research_rules.normalize_domain(lead.company_website),
            lead_id=lead.id,
            origin="record",
        )
        self.session.add(subject)
        await self.session.flush()
        return subject

    async def _new_person(
        self,
        name: str,
        company: ResearchSubject | None,
        *,
        contact_id: uuid.UUID | None = None,
        lead_id: uuid.UUID | None = None,
    ) -> ResearchSubject:
        subject = ResearchSubject(
            org_id=self.org_id,
            kind="person",
            display_name=name,
            normalized_name=research_rules.normalize_name(name),
            contact_id=contact_id,
            lead_id=lead_id,
            company_subject_id=company.id if company else None,
            origin="record",
        )
        self.session.add(subject)
        await self.session.flush()
        return subject

    async def latest_run(self, subject_id: uuid.UUID) -> ResearchRun | None:
        """The newest run of any status — what the brief says about the last attempt."""
        return (
            await self.session.execute(
                select(ResearchRun)
                .where(ResearchRun.org_id == self.org_id)
                .where(ResearchRun.subject_id == subject_id)
                .order_by(ResearchRun.created_at.desc(), ResearchRun.id.desc())
                .limit(1)
            )
        ).scalar_one_or_none()

    async def write_facts(
        self, subject_id: uuid.UUID, run_id: uuid.UUID, facts: Sequence[FactCandidate]
    ) -> list[ResearchFact]:
        """Replace the subject's facts with this run's (one per field, first wins)."""
        await self.session.execute(
            delete(ResearchFact)
            .where(ResearchFact.org_id == self.org_id)
            .where(ResearchFact.subject_id == subject_id)
        )
        rows: list[ResearchFact] = []
        seen: set[str] = set()
        for f in facts:
            if f.field in seen:
                continue
            seen.add(f.field)
            rows.append(
                ResearchFact(
                    org_id=self.org_id, subject_id=subject_id, run_id=run_id,
                    field=f.field, value=f.value, value_number=f.value_number,
                    currency=f.currency, source_title=f.source_title[:300],
                    source_url=f.source_url, quote=f.quote, published_at=f.published_at,
                    retrieved_at=f.retrieved_at, service=f.service, value_json=f.value_json,
                    date_basis=f.date_basis,
                )
            )
        self.session.add_all(rows)
        await self.session.flush()
        return rows

    async def known_stories(
        self, subject_id: uuid.UUID, limit: int = 30
    ) -> list[tuple[str, str]]:
        """(fingerprint, headline) of the subject's most recent items — what a
        read is told is already held, so it can say "same story" instead of
        reporting it again."""
        rows = await self.session.execute(
            select(ResearchItem.fingerprint, ResearchItem.headline)
            .where(ResearchItem.org_id == self.org_id)
            .where(ResearchItem.subject_id == subject_id)
            .order_by(ResearchItem.published_at.desc(), ResearchItem.created_at.desc())
            .limit(limit)
        )
        return [(fp, headline) for fp, headline in rows.all()]

    async def write_items(
        self, subject_id: uuid.UUID, run_id: uuid.UUID, items: Sequence[ItemCandidate]
    ) -> list[ResearchItem]:
        """Upsert by fingerprint: a story already held gains this source. An
        item citing a page a held story already cites is that story, whatever
        its headline (`research_rules.route_held_page`)."""
        held = research_rules.held_pages(
            (
                await self.session.execute(
                    select(ResearchItem.fingerprint, ResearchItem.source_url,
                           ResearchItem.extra_sources)
                    .where(ResearchItem.org_id == self.org_id)
                    .where(ResearchItem.subject_id == subject_id)
                    .order_by(ResearchItem.created_at)
                )
            ).all()
        ) if items else {}
        merged: dict[str, ItemCandidate] = {}
        for item in (research_rules.route_held_page(i, held) for i in items):
            prior = merged.get(item.fingerprint)
            merged[item.fingerprint] = (
                item if prior is None else research_rules.merge_item(prior, item)
            )
        if not merged:
            return []
        existing = {
            row.fingerprint: row
            for row in (
                await self.session.execute(
                    select(ResearchItem)
                    .where(ResearchItem.org_id == self.org_id)
                    .where(ResearchItem.subject_id == subject_id)
                    .where(ResearchItem.fingerprint.in_(list(merged)))
                )
            ).scalars()
        }
        out: list[ResearchItem] = []
        for fp, incoming in merged.items():
            row = existing.get(fp)
            if row is None:
                row = ResearchItem(
                    org_id=self.org_id, subject_id=subject_id, run_id=run_id, fingerprint=fp,
                )
                self.session.add(row)
                result = incoming
            else:
                result = research_rules.merge_item(_as_candidate(row), incoming)
            for name in _ITEM_FIELDS:
                setattr(row, name, getattr(result, name))
            row.headline = result.headline[:300]
            row.source_title = result.source_title[:300]
            row.extra_sources = list(result.extra_sources)
            out.append(row)
        await self.session.flush()
        return out

    async def write_competitors(
        self, subject_id: uuid.UUID, competitors: Sequence[CompetitorCandidate]
    ) -> list[tuple[CompetitorCandidate, ResearchSubject]]:
        """Upsert the competitor links; returns (candidate, competitor subject)
        for each link kept, in order. A link the user removed stays removed and
        is not returned."""
        kept: list[tuple[CompetitorCandidate, ResearchSubject]] = []
        for c in competitors:
            match = [ResearchSubject.normalized_name == research_rules.normalize_name(c.name)]
            if c.website_domain:
                match.append(ResearchSubject.website_domain == c.website_domain)
            other = (
                await self.session.execute(
                    select(ResearchSubject)
                    .where(ResearchSubject.org_id == self.org_id)
                    .where(ResearchSubject.kind == "company")
                    .where(ResearchSubject.id != subject_id)
                    .where(or_(*match))
                    .order_by(ResearchSubject.created_at)
                    .limit(1)
                )
            ).scalar_one_or_none()
            if other is None:
                other = ResearchSubject(
                    org_id=self.org_id, kind="company", display_name=c.name[:255],
                    normalized_name=research_rules.normalize_name(c.name),
                    website_domain=c.website_domain, origin="competitor",
                    company_subject_id=subject_id,
                )
                self.session.add(other)
                await self.session.flush()
            link = (
                await self.session.execute(
                    select(ResearchCompetitor)
                    .where(ResearchCompetitor.org_id == self.org_id)
                    .where(ResearchCompetitor.subject_id == subject_id)
                    .where(ResearchCompetitor.competitor_subject_id == other.id)
                )
            ).scalar_one_or_none()
            if link is not None and link.removed_by_user:
                continue
            if link is None:
                link = ResearchCompetitor(
                    org_id=self.org_id, subject_id=subject_id,
                    competitor_subject_id=other.id, added_by="research",
                )
                self.session.add(link)
            link.snapshot = c.snapshot
            link.source_title = c.cited.source_title[:300]
            link.source_url = c.cited.source_url
            link.quote = c.cited.quote
            link.published_at = c.cited.published_at
            link.date_basis = c.cited.date_basis
            kept.append((c, other))
        await self.session.flush()
        return kept

    # ── reading: the feed of items, who looked when, who typed a field ──

    async def _require_enabled(self) -> None:
        if not await self._enabled():
            raise NotFound("Not found.")

    async def _gate_subject(self, subject: ResearchSubject) -> None:
        """A subject is visible to whoever can open a record it belongs to: its
        own account, lead or contact; or, for one with no record of its own (a
        competitor, a followed person), a record whose research names it."""
        if _record_of(subject) is not None:
            if not await self._opens(subject):
                raise NotFound("Research subject not found.")
            return
        parents = {
            *(
                (
                    await self.session.execute(
                        select(ResearchCompetitor.subject_id)
                        .where(ResearchCompetitor.org_id == self.org_id)
                        .where(ResearchCompetitor.competitor_subject_id == subject.id)
                    )
                ).scalars()
            ),
            *((subject.company_subject_id,) if subject.company_subject_id else ()),
        }
        rows = (
            (
                await self.session.execute(
                    select(ResearchSubject)
                    .where(ResearchSubject.org_id == self.org_id)
                    .where(ResearchSubject.id.in_(parents))
                )
            ).scalars().all()
            if parents
            else []
        )
        for parent in rows:
            if await self._opens(parent):
                return
        raise NotFound("Research subject not found.")

    async def _opens(self, subject: ResearchSubject) -> bool:
        """Whether this actor can open the record the subject belongs to."""
        from src.services.account_service import AccountService
        from src.services.contact_service import ContactService
        from src.services.lead_service import LeadService

        try:
            if subject.account_id is not None:
                await AccountService(self.session, self.actor).get(subject.account_id)
            elif subject.lead_id is not None:
                await LeadService(self.session, self.actor).get(
                    subject.lead_id, include_terminal=True
                )
            elif subject.contact_id is not None:
                await ContactService(self.session, self.actor).get(subject.contact_id)
            else:
                return False
        except NotFound:
            return False
        return True

    async def item_page(
        self, subject_id: uuid.UUID, *, offset: int, limit: int, subject_name: str | None = None
    ) -> tuple[list[ItemView], int]:
        """One page of a subject's items, newest first, and the full count (SQL)."""
        base = (
            select(ResearchItem)
            .where(ResearchItem.org_id == self.org_id)
            .where(ResearchItem.subject_id == subject_id)
        )
        total = (
            await self.session.execute(select(func.count()).select_from(base.subquery()))
        ).scalar_one()
        rows = (
            await self.session.execute(
                base.order_by(
                    ResearchItem.published_at.desc(),
                    ResearchItem.created_at.desc(),
                    ResearchItem.id,
                )
                .offset(offset)
                .limit(limit)
            )
        ).scalars().all()
        return [item_view(r, subject_name) for r in rows], int(total)

    async def items(
        self,
        *,
        subject_id: uuid.UUID | None = None,
        account_id: uuid.UUID | None = None,
        lead_id: uuid.UUID | None = None,
        contact_id: uuid.UUID | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> dict[str, Any]:
        """A subject's news, paginated on the server (`page_size` capped at 50).
        A record's news is its company's."""
        await self._require_enabled()
        given = [v for v in (subject_id, account_id, lead_id, contact_id) if v is not None]
        if len(given) != 1:
            raise Validation("Name exactly one of subject, account, lead or contact.")
        page = max(1, page)
        page_size = min(max(1, page_size), ITEMS_PAGE_MAX)
        subject: ResearchSubject | None
        record = next(
            (
                (kind, rid)
                for kind, rid in (
                    ("accounts", account_id), ("leads", lead_id), ("contacts", contact_id)
                )
                if rid is not None
            ),
            None,
        )
        if record is not None:
            _, subject, _ = await self.record_subjects(*record)
        else:
            subject = await self._subject(subject_id)
            await self._gate_subject(subject)
        if subject is None:
            views, total = [], 0
        else:
            name = None if subject.account_id is not None else subject.display_name
            views, total = await self.item_page(
                subject.id, offset=(page - 1) * page_size, limit=page_size, subject_name=name
            )
        return {
            "items": [item_dict(v) for v in views],
            "total": total,
            "page": page,
            "page_size": page_size,
        }

    async def _subject(self, subject_id: uuid.UUID | None) -> ResearchSubject:
        subject = (
            await self.session.execute(
                select(ResearchSubject)
                .where(ResearchSubject.org_id == self.org_id)
                .where(ResearchSubject.id == subject_id)
            )
        ).scalar_one_or_none()
        if subject is None:
            raise NotFound("Research subject not found.")
        return subject

    async def gate_decision(self, subject_id: uuid.UUID | None) -> None:
        """The Researcher's AgentDecision rows are research: readable only while
        research is on (and, for a person, person research too) by someone who
        can see the subject. Everything else is a 404, so nothing is revealed —
        not even that a decision exists."""
        await self._require_enabled()
        subject = await self._subject(subject_id)
        if subject.kind == "person" and not await self._person_enabled():
            raise NotFound("Not found.")
        try:
            await self._gate_followable(subject)
        except PermissionDenied as exc:
            raise NotFound("Not found.") from exc

    async def unfollow(self, subject_id: uuid.UUID) -> None:
        """Stop following a subject.

        A followed-only person goes entirely, in this call (spec 8a): the row is
        deleted, so their facts, items and views cascade with it. Runs and cost
        lines stay for the money, with the subject reference cleared by the
        database and the person's name wiped from the kept runs. A company —
        followed-only or a record's — stops being watched by hand and keeps its
        facts (a record's company stays on the watchlist while it has open
        pipeline). A person who belongs to a record goes only when the record does.
        """
        await self._require_enabled()
        subject = await self._subject(subject_id)
        followed_only = subject.origin == "followed" and _record_of(subject) is None
        if subject.kind == "person" and followed_only:
            from src.services.research_ledger_service import MONEY_ROLES

            # Deleting a followed person is irreversible: only who followed them
            # or a manager may do it, not anyone who can merely see the company.
            if subject.followed_by_user_id != self.actor.user_id and (
                self.actor.role not in MONEY_ROLES
            ):
                raise PermissionDenied(
                    "Only the person who followed them, or a manager, can stop following them."
                )
        else:
            if subject.followed_by_user_id != self.actor.user_id:
                await self._gate_subject(subject)
            if subject.kind == "person":
                raise Validation(
                    "This person is a contact; remove the contact to remove their research."
                    if subject.contact_id is not None
                    else "This person is on a lead; remove the lead to remove their research."
                )
        await self.write_audit(
            action="research.unfollowed", entity_type="research_subjects",
            entity_id=subject.id,
            context=(
                {"kind": "person"}
                if subject.kind == "person"
                else {"kind": subject.kind, "label": subject.display_name}
            ),
        )
        if subject.kind == "company":
            subject.watch = False
            await self.session.flush()
            return
        await self.session.delete(subject)
        await self.session.flush()

    async def mark_viewed(self, kind: str, record_id: uuid.UUID) -> None:
        """This user has looked at the brief now: "new since you last looked" resets
        (for the company and, on a lead or contact, the person)."""
        await self._require_enabled()
        _, company, person = await self.record_subjects(kind, record_id)
        now = datetime.now(UTC)
        # A subject not made yet was never researched, so there is nothing to have seen.
        for subject in (s for s in (company, person) if s is not None):
            await self.session.execute(
                insert(ResearchView)
                .values(
                    id=uuid.uuid4(), org_id=self.org_id, user_id=self.actor.user_id,
                    subject_id=subject.id, last_viewed_at=now,
                    # A Core insert: `before_flush` never sees it, so the
                    # division is stated, not stamped (0111).
                    division=subject.division,
                )
                .on_conflict_do_update(
                    constraint="uq_research_views_user_subject",
                    set_={"last_viewed_at": now},
                )
            )

    async def last_viewed_at(self, subject_id: uuid.UUID) -> datetime | None:
        return (
            await self.session.execute(
                select(ResearchView.last_viewed_at)
                .where(ResearchView.org_id == self.org_id)
                .where(ResearchView.user_id == self.actor.user_id)
                .where(ResearchView.subject_id == subject_id)
            )
        ).scalar_one_or_none()

    async def unseen_material(
        self,
        *,
        account_ids: Sequence[uuid.UUID],
        lead_ids: Sequence[uuid.UUID],
        published_since: date,
    ) -> list[tuple[ResearchItem, ResearchSubject]]:
        """Material news on these accounts' and leads' companies that this user
        has not seen: Today's news, with each item's company subject.

        Unseen is `research_rules.new_since` in SQL: no view of the subject, or
        the item was found (created) after the last view. Nothing while
        research is off. The callers pass records the actor owns; the subjects
        are looked up by those ids, never discovered.
        """
        if not (account_ids or lead_ids) or not await self._enabled():
            return []
        keys = []
        if account_ids:
            keys.append(ResearchSubject.account_id.in_(account_ids))
        if lead_ids:
            keys.append(ResearchSubject.lead_id.in_(lead_ids))
        rows = await self.session.execute(
            select(ResearchItem, ResearchSubject)
            .join(ResearchSubject, ResearchSubject.id == ResearchItem.subject_id)
            .outerjoin(
                ResearchView,
                and_(
                    ResearchView.org_id == self.org_id,
                    ResearchView.user_id == self.actor.user_id,
                    ResearchView.subject_id == ResearchItem.subject_id,
                ),
            )
            .where(ResearchItem.org_id == self.org_id)
            .where(ResearchSubject.org_id == self.org_id)
            .where(ResearchSubject.kind == "company")
            .where(or_(*keys))
            .where(ResearchItem.material.is_(True))
            .where(ResearchItem.published_at >= published_since)
            .where(
                or_(
                    ResearchView.id.is_(None),
                    ResearchItem.created_at > ResearchView.last_viewed_at,
                )
            )
            .order_by(ResearchItem.published_at.desc(), ResearchItem.created_at.desc())
        )
        return [(item, subject) for item, subject in rows.all()]

    async def account_news_timeline(self, account_id: uuid.UUID) -> list[dict[str, Any]]:
        """Every news item on an account's company, as entries for a composed
        timeline (the deal and customer workspaces). The caller has already
        opened the account through its own gate. Nothing while research is off."""
        if not await self._enabled():
            return []
        subject = await self.subject_for("accounts", account_id)
        if subject is None:
            return []
        rows = (
            await self.session.execute(
                select(ResearchItem)
                .where(ResearchItem.org_id == self.org_id)
                .where(ResearchItem.subject_id == subject.id)
            )
        ).scalars()
        return [
            {
                "ts": item.published_at.isoformat(),
                "kind": "news",
                "title": item.headline,
                "ref": {"type": "research_items", "id": str(item.id)},
                "source": "researcher",
            }
            for item in rows
        ]

    async def typed_by(
        self, kind: str, record_id: uuid.UUID, fields: Mapping[str, Sequence[str]]
    ) -> dict[str, str]:
        """Who typed each brief field on the record, from its audit trail.

        `fields` maps a brief row to the record columns behind it. The newest
        `*.updated` row that changed one of them names the person; with none,
        the `*.created` row's actor typed it at intake.
        """
        entity, changes_key, noun = _AUDITED[kind]
        rows = (
            await self.session.execute(
                select(AuditLog.action, AuditLog.user_id, AuditLog.context)
                .where(AuditLog.org_id == self.org_id)
                .where(AuditLog.entity_type == entity)
                .where(AuditLog.entity_id == record_id)
                .where(AuditLog.action.in_((f"{noun}.updated", f"{noun}.created")))
                .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
                .limit(TYPED_BY_AUDIT_ROWS)
            )
        ).all()
        user_ids = {u for _, u, _ in rows if u is not None}
        names = (
            {
                u.id: u.full_name
                for u in (
                    await self.session.execute(
                        select(User).where(User.org_id == self.org_id).where(User.id.in_(user_ids))
                    )
                ).scalars()
            }
            if user_ids
            else {}
        )
        created = next((r for r in rows if r[0] == f"{noun}.created"), None)
        out: dict[str, str] = {}
        for brief_field, columns in fields.items():
            changed = next(
                (
                    r for r in rows
                    if r[0] == f"{noun}.updated"
                    and any(c in ((r[2] or {}).get(changes_key) or {}) for c in columns)
                ),
                None,
            )
            if changed is not None:
                who = names.get(changed[1])
                out[brief_field] = f"set on the {noun} by {who}" if who else f"set on the {noun}"
            elif created is not None:
                who = names.get(created[1])
                out[brief_field] = f"typed at intake by {who}" if who else "typed at intake"
        return out


def _person_name(first: str | None, last: str | None) -> str:
    return " ".join(" ".join(p for p in (first, last) if p and p.strip()).split())[:255]


def _lead_person_name(lead: Lead) -> str:
    return _person_name(lead.contact_first_name, lead.contact_last_name)


def _lead_company_name(lead: Lead) -> str:
    return " ".join((lead.company_name or "").split())[:255]


def _names_a_person(kind: str, record: Any) -> bool:
    if kind == "leads":
        return bool(_lead_person_name(record))
    if kind == "contacts":
        return bool(_person_name(record.first_name, record.last_name))
    return False


def _record_of(subject: ResearchSubject) -> uuid.UUID | None:
    return subject.account_id or subject.lead_id or subject.contact_id


@dataclass(frozen=True)
class FollowTarget:
    """What someone typed into Following, read as a company or a person."""

    kind: str  # company|person
    display_name: str
    website_domain: str | None = None
    company_number: str | None = None
    registry: str | None = None
    linkedin_url: str | None = None


FOLLOW_QUERY_MAX = 500
_URL_RX = re.compile(r"^[a-z][a-z0-9+.-]*://", re.IGNORECASE)
_BARE_HOST_RX = re.compile(r"^[\w-]+(\.[\w-]+)*\.[a-z]{2,}([/?#].*)?$", re.IGNORECASE)
#: A US SEC filer number (CIK): up to ten digits, zero padding optional.
_COMPANY_NUMBER_RX = re.compile(r"^\d{1,10}$")
_LINKEDIN_PERSON_RX = re.compile(r"^/in/([^/?#]+)", re.IGNORECASE)


def linkedin_profile(value: str | None) -> str | None:
    """A LinkedIn profile page in one canonical spelling, or None."""
    if not value or not value.strip():
        return None
    v = value.strip()
    if not _URL_RX.match(v):
        v = "https://" + v
    parts = urlsplit(v)
    host = (parts.hostname or "").lower()
    if host != "linkedin.com" and not host.endswith(".linkedin.com"):
        return None
    m = _LINKEDIN_PERSON_RX.match(parts.path)
    return f"https://www.linkedin.com/in/{m.group(1).lower()}" if m else None


def parse_follow_query(query: str) -> FollowTarget:
    """A website (a LinkedIn profile page is a person), else a company name."""
    q = " ".join((query or "").split())
    if not q:
        raise Validation(
            "Type a company name or website, or a person's LinkedIn page.",
            details={"field": "query"},
        )
    if len(q) > FOLLOW_QUERY_MAX:
        raise Validation("That is too long to follow.", details={"field": "query"})
    if _URL_RX.match(q) or (" " not in q and _BARE_HOST_RX.match(q)):
        host = research_rules.normalize_domain(q)
        if host == "linkedin.com" or (host or "").endswith(".linkedin.com"):
            profile = linkedin_profile(q)
            if profile is None:
                raise Validation(
                    "A LinkedIn company page can't be followed; type the company's "
                    "website or name.",
                    details={"field": "query"},
                )
            return FollowTarget(
                kind="person", display_name=_name_from_slug(profile), linkedin_url=profile,
            )
        if host:
            return FollowTarget(kind="company", display_name=host[:255], website_domain=host)
    number = q.replace(" ", "").upper()
    if _COMPANY_NUMBER_RX.match(number):
        cik = str(int(number))
        return FollowTarget(
            kind="company", display_name=cik, company_number=cik, registry="sec"
        )
    return FollowTarget(kind="company", display_name=q[:255])


def _name_from_slug(profile: str) -> str:
    """"ola-fenn-4a1b9c" reads as "Ola Fenn" (the profile's id suffix dropped)."""
    slug = unquote(profile.rsplit("/", 1)[-1])
    words = [w for w in re.split(r"[-_]+", slug) if w and not any(ch.isdigit() for ch in w)]
    return (" ".join(w.capitalize() for w in words) or slug)[:255]


def subject_dict(subject: ResearchSubject) -> dict[str, Any]:
    """A subject as Following shows it: what it is, which record it joined."""
    record = next(
        (
            {"kind": kind, "id": str(rid)}
            for kind, rid in (
                ("accounts", subject.account_id), ("contacts", subject.contact_id),
                ("leads", subject.lead_id),
            )
            if rid is not None
        ),
        None,
    )
    return {
        "id": str(subject.id),
        "kind": subject.kind,
        "display_name": subject.display_name,
        "website_domain": subject.website_domain,
        "company_number": subject.company_number,
        "linkedin_url": subject.linkedin_url,
        "origin": subject.origin,
        "record": record,
        "watch": subject.watch,
        "follow_competitors": subject.follow_competitors,
        "followed_at": subject.followed_at.isoformat() if subject.followed_at else None,
    }


#: The most audit rows `typed_by` reads per record; older edits fall back to intake.
TYPED_BY_AUDIT_ROWS = 200
ITEMS_PAGE_MAX = 50
#: kind → (audit entity_type, context key holding the changed columns, action noun)
_AUDITED: dict[str, tuple[str, str, str]] = {
    "accounts": ("accounts", "changes", "account"),
    "leads": ("leads", "changed", "lead"),
}


def source_view(row: Any) -> SourceView:
    """A fact's or an item's source. A fact row carries `date_basis`; an item
    row has none because an undated item is never kept ("published")."""
    return SourceView(
        title=row.source_title, url=row.source_url, quote=row.quote,
        published_at=row.published_at, service=row.service,
        date_basis=getattr(row, "date_basis", "published"),
    )


def item_view(row: ResearchItem, subject_name: str | None = None) -> ItemView:
    return ItemView(
        id=row.id, headline=row.headline, summary=row.summary, kind=row.kind, tone=row.tone,
        material=row.material, source=source_view(row), source_count=row.source_count,
        company_confirmed=row.company_confirmed, found_at=row.created_at,
        subject_name=subject_name,
    )


def item_dict(view: ItemView) -> dict[str, Any]:
    return {**asdict(view), "confirmation_label": research_rules.confirmation_label(view)}
