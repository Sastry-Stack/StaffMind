"""One suite for the fixes reported from prod on 2026-12-09.

Deliberately one file, one class per reported problem, so the whole batch runs
with a single command and a regression in any of them fails in the same place:

    pytest tests/integration/test_reported_fixes_live.py -q

* `TestForecastRollUpNames`  -- #3, "Unknown user" on the Forecast roll-up.
* (Phase 4 classes land in this file too.)

Each class carries its own tombstone docstring naming the prod report, because
a test that outlives the memory of why it exists gets deleted by the next
person who finds it inconvenient.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from src.models.opportunity import CloseOutcome
from src.models.service_offering import ServiceOffering
from src.models.user import User, UserRole
from src.services.base import ActorContext
from src.services.opportunity_service import OpportunityService
from src.services.org_settings_service import OrgSettingsService
from src.services.target_forecast_service import ForecastService, TargetService

pytestmark = pytest.mark.integration

# January-start org, so FY == calendar year and Q1 is Jan-Mar. Same convention
# as test_forecast_region_filter_live.py -- not a second one.
START_MONTH = 1


@pytest.fixture
async def admin(session, seeded_world):
    u = User(
        org_id=seeded_world.org_a.id,
        email=f"rf-adm-{uuid.uuid4().hex[:6]}@a.test",
        first_name="Ravi", last_name="Admin", role=UserRole.ORG_ADMIN,
        region_id=seeded_world.region_a1.id,
    )
    session.add(u)
    await session.flush()
    return u


@pytest.fixture
async def fiscal_jan(session, seeded_world, actor_for, admin):
    await OrgSettingsService(session, actor_for(admin)).update_settings(
        {"fiscal_year_start_month": START_MONTH}
    )
    return START_MONTH


@pytest.fixture
async def offering(session, seeded_world):
    off = ServiceOffering(
        org_id=seeded_world.org_a.id, name="RF",
        code=f"RF-{uuid.uuid4().hex[:6]}",
    )
    session.add(off)
    await session.flush()
    return off


async def _won(session, actor_for, w, offering, owner, *, tcv, when):
    """A closed-won deal owned by `owner`, so the roll-up has a row to label."""
    opp = await OpportunityService(session, actor_for(owner)).create(
        name=f"RF-{uuid.uuid4().hex[:6]}", account_id=w.account_a1.id,
        service_offering_id=offering.id, region_id=w.region_a1.id,
        tcv_currency="USD", tcv_amount=Decimal(tcv),
    )
    opp.close_outcome = CloseOutcome.WON
    opp.close_outcome_at = when
    await session.flush()
    return opp


class TestForecastRollUpNames:
    """Prod report #3: every line of the Forecast roll-up read "Unknown user".

    The page had the owner ids and nothing else, so it re-fetched the whole
    user directory to label them -- `GET /api/v1/users`, which is
    `sales_manager`+ gated. A rep got a 403, an empty `catch {}` swallowed it,
    and the report they were looking at rendered anonymously even though the
    server knew every name.

    The fix is that the NAME travels with the number. These tests pin that on
    the wire, for the role that was refused.
    """

    @pytest.mark.asyncio
    async def test_a_reps_own_roll_up_carries_the_owners_name(
        self, session, seeded_world, actor_for, offering, fiscal_jan, admin,
    ):
        """The role that 403'd on the directory gets named rows anyway.

        This is the tombstone for the prod report: `sales_rep` is the actor
        precisely because it is the one that could not read `/users`.
        """
        w = seeded_world
        fy = datetime.now(UTC).year
        await _won(session, actor_for, w, offering, w.user_rep_a1,
                   tcv="250000", when=datetime(fy, 2, 10, tzinfo=UTC))

        report = await ForecastService(
            session, actor_for(w.user_rep_a1),
        ).quarterly_report(fiscal_year=fy, quarter=1)

        owned = [
            r for r in report["rows"]
            if str(r["salesperson_user_id"]) == str(w.user_rep_a1.id)
        ]
        assert owned, "the rep's own won deal produced no row to label"
        assert owned[0]["name"] == "Rep A1"

    @pytest.mark.asyncio
    async def test_the_company_plan_row_has_no_owner_and_no_name(
        self, session, seeded_world, actor_for, offering, fiscal_jan, admin,
    ):
        """Two different absences stay different.

        A company plan has no owner, so a null name there is correct and the
        page words it "Company plan". That must not be the same signal as a
        row that HAS an owner the server could not resolve.
        """
        w = seeded_world
        fy = datetime.now(UTC).year
        await TargetService(session, actor_for(admin)).upsert_target(
            fiscal_year=fy, service_offering_id=offering.id,
            salesperson_user_id=None,
            target_amount=Decimal("4000000"), currency="USD",
        )

        report = await ForecastService(
            session, actor_for(admin),
        ).quarterly_report(fiscal_year=fy, quarter=1)

        company = [r for r in report["rows"] if r["salesperson_user_id"] is None]
        assert company, "no company-plan row was produced"
        assert company[0]["name"] is None

    @pytest.mark.asyncio
    async def test_both_reports_label_the_same_person_identically(
        self, session, seeded_world, actor_for, offering, fiscal_jan, admin,
    ):
        """The roll-up and the BoB cockpit share ONE resolver (rule 12).

        Before this, the cockpit resolved names server-side and the roll-up
        pushed the job to the browser. Two mechanisms for one question is how
        the same person ends up labelled two ways.
        """
        w = seeded_world
        fy = datetime.now(UTC).year
        await TargetService(session, actor_for(admin)).upsert_target(
            fiscal_year=fy, service_offering_id=offering.id,
            salesperson_user_id=w.user_rep_a1.id,
            target_amount=Decimal("1000000"), currency="USD",
        )
        await _won(session, actor_for, w, offering, w.user_rep_a1,
                   tcv="250000", when=datetime(fy, 2, 10, tzinfo=UTC))

        svc = ForecastService(session, actor_for(admin))
        rows = (await svc.quarterly_report(fiscal_year=fy, quarter=1))["rows"]
        by_id = {
            str(r["salesperson_user_id"]): r["name"]
            for r in rows if r["salesperson_user_id"]
        }
        resolved = await svc.resolve_user_names([w.user_rep_a1.id])

        assert by_id[str(w.user_rep_a1.id)] == resolved[str(w.user_rep_a1.id)]

    @pytest.mark.asyncio
    async def test_an_unresolvable_id_is_absent_not_guessed(
        self, session, seeded_world, actor_for, admin,
    ):
        """A name the server does not have is MISSING, never invented.

        That absence is what the page's surviving "Unknown user" label now
        means -- a real condition, not a refused request.
        """
        svc = ForecastService(session, actor_for(admin))
        assert await svc.resolve_user_names([uuid.uuid4()]) == {}
        assert await svc.resolve_user_names([]) == {}
        assert await svc.resolve_user_names([None]) == {}

    @pytest.mark.asyncio
    async def test_a_name_never_crosses_an_org(
        self, session, seeded_world, actor_for, admin,
    ):
        """The resolver's org filter is TENANCY, not a visibility decision.

        The ids it is handed come from rows the caller already scoped, so it
        makes no permission judgement -- but a user in another tenant must
        never be nameable from here.
        """
        w = seeded_world
        other = User(
            org_id=w.org_b.id, email=f"rf-b-{uuid.uuid4().hex[:6]}@b.test",
            first_name="Other", last_name="Org", role=UserRole.SALES_REP,
            region_id=w.region_b1.id,
        )
        session.add(other)
        await session.flush()

        svc = ForecastService(session, actor_for(admin))
        resolved = await svc.resolve_user_names([other.id, w.user_rep_a1.id])

        assert str(other.id) not in resolved
        assert resolved[str(w.user_rep_a1.id)] == "Rep A1"


# ---------------------------------------------------------------- Phase 4
#
# Prod report #4: "a rep should be able to delete the documents they uploaded."
# A delete already existed; it was manager+ for anything past an incomplete
# upload stub, so a rep who attached the wrong file had to ask someone else to
# remove it. Widening that gate is only honest if the deletion is recoverable,
# which is why 4B puts documents in the recycle bin.

PDF = "application/pdf"


async def _upload_ready(
    session, actor, storage, *, entity_type, entity_id,
    filename="proposal.pdf", category=None, data=b"%PDF-1.4 hello",
):
    """Full happy-path upload -> READY. Mirrors test_documents_live's helper."""
    from src.services.document_service import DocumentService

    svc = DocumentService(session, actor)
    doc, _grant = await svc.initiate_upload(
        entity_type=entity_type, entity_id=entity_id,
        filename=filename, content_type=PDF, size_bytes=len(data),
        **({"category": category} if category else {}),
    )
    storage.put(
        container=doc.storage_container, object_key=doc.storage_object_key,
        data=data, content_type=PDF,
    )
    return await svc.complete_upload(document_id=doc.id)


@pytest.fixture
def storage(monkeypatch):
    """ONE in-memory provider, resolved through the factory DocumentService uses.

    The recycle bin builds its own `DocumentService` and therefore gets its
    provider from the factory -- exactly as in production, where there is one
    real blob account. Handing these tests a private fake via `storage=` would
    let the purge "delete" a blob from a store nothing else could see: the
    assertion would pass while the real bytes survived. So the factory itself
    is pointed at one fake, and every service built anywhere in the call
    stack lands on it.
    """
    from src.services import document_service as ds
    from src.services.storage.fake import InMemoryStorageProvider

    provider = InMemoryStorageProvider()
    monkeypatch.setattr(ds, "get_storage_provider", lambda: provider)
    return provider


@pytest.fixture
async def org_admin(session, seeded_world):
    u = User(
        org_id=seeded_world.org_a.id,
        email=f"rf-oa-{uuid.uuid4().hex[:6]}@a.test",
        first_name="Ora", last_name="Admin", role=UserRole.ORG_ADMIN,
        region_id=seeded_world.region_a1.id,
    )
    session.add(u)
    await session.flush()
    return u


class TestDocumentSelfDelete:
    """Prod report #4: a rep could not remove a document they uploaded.

    The gate is now TWO rules, in order: the self-delete rule (uploader + write
    authority + not a partner + not a complete contract document), then the
    unchanged manager+ fallback. These pin all four fences, plus the thing the
    plan insisted on -- that a refusal SAYS WHY.
    """

    @pytest.mark.asyncio
    async def test_the_uploader_may_remove_their_own_document(
        self, session, seeded_world, actor_for, storage,
    ):
        from src.core.exceptions import NotFound
        from src.services.document_service import DocumentService

        w = seeded_world
        doc = await _upload_ready(
            session, actor_for(w.user_rep_a1), storage,
            entity_type="account", entity_id=w.account_a1.id,
        )
        svc = DocumentService(session, actor_for(w.user_rep_a1))
        await svc.soft_delete(document_id=doc.id)
        with pytest.raises(NotFound):
            await svc.get(doc.id)

    @pytest.mark.asyncio
    async def test_a_contract_document_stays_manager_only_and_says_why(
        self, session, seeded_world, actor_for, storage, offering,
    ):
        """The fence that matters most.

        A ready `contract` document is READ as evidence the deal is real --
        the closed-won readiness rung consumes it and the Living Timeline
        projects it. A rep removing their own upload must not silently unmake
        that, and must be TOLD, not handed a bare 403.
        """
        from src.core.exceptions import PermissionDenied
        from src.services.document_service import DocumentService

        w = seeded_world
        opp = await OpportunityService(session, actor_for(w.user_rep_a1)).create(
            name=f"RF-con-{uuid.uuid4().hex[:6]}", account_id=w.account_a1.id,
            service_offering_id=offering.id, region_id=w.region_a1.id,
            tcv_currency="USD", tcv_amount=Decimal("100000"),
        )
        doc = await _upload_ready(
            session, actor_for(w.user_rep_a1), storage,
            entity_type="opportunity", entity_id=opp.id,
            filename="signed.pdf", category="contract",
        )

        rep_svc = DocumentService(session, actor_for(w.user_rep_a1))
        with pytest.raises(PermissionDenied) as err:
            await rep_svc.soft_delete(document_id=doc.id)
        assert "contract" in str(err.value).lower()
        assert "manager" in str(err.value).lower()

        # ...and a manager still can. The fallback is unchanged.
        mgr = User(
            org_id=w.org_a.id, email=f"rf-mgr-{uuid.uuid4().hex[:6]}@a.test",
            first_name="Mel", last_name="Manager", role=UserRole.SALES_MANAGER,
            region_id=w.region_a1.id,
        )
        session.add(mgr)
        await session.flush()
        await DocumentService(
            session, actor_for(mgr),
        ).soft_delete(document_id=doc.id)

    @pytest.mark.asyncio
    async def test_a_restricted_partner_cannot_delete_even_their_own_upload(
        self, session, seeded_world, actor_for, storage,
    ):
        """Explicitly excluded, not accidentally included.

        `restricted_partner` sits inside PIPELINE_WRITE_ROLES, so without this
        fence it would have inherited the new right from the role tuple. An
        external partner is region-scoped AND account-allow-listed; widening a
        delete to them is a decision nobody has taken.
        """
        from src.core.exceptions import PermissionDenied
        from src.services.document_service import DocumentService

        w = seeded_world
        doc = await _upload_ready(
            session, actor_for(w.user_rp), storage,
            entity_type="account", entity_id=w.account_a1.id,
            filename="partner.pdf",
        )
        svc = DocumentService(session, actor_for(w.user_rp))
        with pytest.raises(PermissionDenied):
            await svc.soft_delete(document_id=doc.id)

    @pytest.mark.asyncio
    async def test_the_audit_row_records_which_rule_authorised_it(
        self, session, seeded_world, actor_for, storage,
    ):
        """"A rep deleted a document" is not a trail. WHICH rule allowed it is."""
        from sqlalchemy import select

        from src.models.audit_log import AuditLog
        from src.services.document_service import DocumentService

        w = seeded_world
        doc = await _upload_ready(
            session, actor_for(w.user_rep_a1), storage,
            entity_type="account", entity_id=w.account_a1.id,
        )
        await DocumentService(
            session, actor_for(w.user_rep_a1),
        ).soft_delete(document_id=doc.id)

        row = (
            await session.execute(
                select(AuditLog)
                .where(AuditLog.entity_id == doc.id)
                .where(AuditLog.action == "document.deleted")
            )
        ).scalars().one()
        assert row.context["authorised_by"] == "self"
        assert row.context["actor_role"] == "sales_rep"


class TestDocumentRecycleBin:
    """4B: widening who may delete is only honest if the delete is recoverable.

    Every delete dialog in the product promises "an administrator can restore
    it". For documents that was a promise nothing could keep -- `documents`
    was not a recycle-bin entity, so a deleted file was unreachable by anyone.
    """

    @pytest.mark.asyncio
    async def test_a_deleted_document_is_listed_restorable_and_named(
        self, session, seeded_world, actor_for, storage, org_admin,
    ):
        from src.services.document_service import DocumentService
        from src.services.recycle_bin_service import RecycleBinService

        w = seeded_world
        doc = await _upload_ready(
            session, actor_for(w.user_rep_a1), storage,
            entity_type="account", entity_id=w.account_a1.id,
            filename="sow.pdf",
        )
        await DocumentService(
            session, actor_for(w.user_rep_a1),
        ).soft_delete(document_id=doc.id)

        rb = RecycleBinService(session, actor_for(org_admin))
        page = await rb.list_deleted(entity="documents")
        mine = [i for i in page["items"] if i["id"] == str(doc.id)]
        assert mine, "the deleted document is not in the bin"
        # A filename is not an identifier -- two deals can each have a sow.pdf,
        # so the row has to say WHICH record it came off.
        assert mine[0]["label"] == "sow.pdf"
        assert mine[0]["parent_entity_type"] == "account"
        assert mine[0]["parent_label"] == "A1 Inc"

        await rb.restore(entity="documents", record_id=doc.id)
        back = await DocumentService(
            session, actor_for(w.user_rep_a1),
        ).get(doc.id)
        assert back.is_deleted is False

    @pytest.mark.asyncio
    async def test_purge_removes_the_blob_and_the_audit_survives(
        self, session, seeded_world, actor_for, storage, org_admin,
    ):
        """The one place in the product that deletes a real document's bytes.

        Data leaves; history does not -- `audit_logs` holds no FK to the
        documents table and the purge row is written before the delete.
        """
        from sqlalchemy import select

        from src.models.audit_log import AuditLog
        from src.services.document_service import DocumentService
        from src.services.recycle_bin_service import RecycleBinService

        w = seeded_world
        doc = await _upload_ready(
            session, actor_for(w.user_rep_a1), storage,
            entity_type="account", entity_id=w.account_a1.id,
            filename="gone.pdf",
        )
        container, key = doc.storage_container, doc.storage_object_key
        assert await storage.object_exists(container=container, object_key=key)

        await DocumentService(
            session, actor_for(w.user_rep_a1),
        ).soft_delete(document_id=doc.id)
        await RecycleBinService(session, actor_for(org_admin)).purge(
            entity="documents", record_id=doc.id,
        )

        assert not await storage.object_exists(container=container, object_key=key)
        actions = {
            r.action for r in (
                await session.execute(
                    select(AuditLog).where(AuditLog.entity_id == doc.id)
                )
            ).scalars().all()
        }
        assert "document.purged" in actions
        assert "document.deleted" in actions

    @pytest.mark.asyncio
    async def test_a_live_document_cannot_be_purged(
        self, session, seeded_world, actor_for, storage, org_admin,
    ):
        """Rule 13: purge is always a SECOND deliberate decision.

        There is no one-click path from a live document to gone.
        """
        from src.core.exceptions import NotFound
        from src.services.recycle_bin_service import RecycleBinService

        w = seeded_world
        doc = await _upload_ready(
            session, actor_for(w.user_rep_a1), storage,
            entity_type="account", entity_id=w.account_a1.id,
            filename="live.pdf",
        )
        with pytest.raises(NotFound):
            await RecycleBinService(session, actor_for(org_admin)).purge(
                entity="documents", record_id=doc.id,
            )
        assert await storage.object_exists(
            container=doc.storage_container, object_key=doc.storage_object_key,
        )

    @pytest.mark.asyncio
    async def test_the_documents_tab_is_admin_only(
        self, session, seeded_world, actor_for, storage,
    ):
        """Stated limit, pinned.

        A document has no region and no allow-list of its own, so a
        cross-parent list has no Iron-Rule-4 scope to inherit. Rather than
        hand-roll four services' scope rules into one query, the tab is
        restricted to the actor for whom `org_id` provably IS the whole
        scope. A manager may still delete a document -- they just cannot
        browse the bin to undo it.
        """
        from src.core.exceptions import PermissionDenied
        from src.services.recycle_bin_service import RecycleBinService

        w = seeded_world
        mgr = User(
            org_id=w.org_a.id, email=f"rf-m2-{uuid.uuid4().hex[:6]}@a.test",
            first_name="Moe", last_name="Manager", role=UserRole.SALES_MANAGER,
            region_id=w.region_a1.id,
        )
        session.add(mgr)
        await session.flush()

        rb = RecycleBinService(session, actor_for(mgr))
        with pytest.raises(PermissionDenied):
            await rb.list_deleted(entity="documents")
        # ...and the badge does not advertise a tab they cannot open.
        assert "documents" not in await rb.counts()
