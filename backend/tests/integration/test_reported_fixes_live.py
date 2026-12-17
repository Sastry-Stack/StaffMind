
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

    @pytest.mark.asyncio
    async def test_a_reps_own_roll_up_carries_the_owners_name(
        self, session, seeded_world, actor_for, offering, fiscal_jan, admin,
    ):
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
        svc = ForecastService(session, actor_for(admin))
        assert await svc.resolve_user_names([uuid.uuid4()]) == {}
        assert await svc.resolve_user_names([]) == {}
        assert await svc.resolve_user_names([None]) == {}

    @pytest.mark.asyncio
    async def test_a_name_never_crosses_an_org(
        self, session, seeded_world, actor_for, admin,
    ):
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


PDF = "application/pdf"


async def _upload_ready(
    session, actor, storage, *, entity_type, entity_id,
    filename="proposal.pdf", category=None, data=b"%PDF-1.4 hello",
):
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
        assert "documents" not in await rb.counts()
