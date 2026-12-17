
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from src.models.goal import GoalAspiration, OpportunityGoalTag

pytestmark = pytest.mark.integration


@pytest.fixture
async def world(session, seeded_world):
    from datetime import UTC, datetime

    from src.models.opportunity import OppStage, Opportunity
    from src.models.service_offering import ServiceOffering
    from src.models.user import User, UserRole

    owner_b = User(
        org_id=seeded_world.org_b.id,
        email=f"owner-{uuid.uuid4().hex[:8]}@example.test",
        first_name="Org", last_name="B Owner",
        role=UserRole.SALES_REP,
        region_id=seeded_world.region_b1.id,
        is_active=True,
    )
    session.add(owner_b)
    await session.flush()

    made: dict[str, dict] = {}
    for attr, acct, owner, region in (
        ("org_a", seeded_world.account_a1, seeded_world.user_rep_a1,
         seeded_world.region_a1),
        ("org_b", seeded_world.account_b1, owner_b, seeded_world.region_b1),
    ):
        org = getattr(seeded_world, attr)
        goal = GoalAspiration(
            org_id=org.id, account_id=acct.id,
            name=f"Goal {uuid.uuid4().hex[:6]}",
            target_currency="USD", fiscal_year=2026,
        )
        offering = ServiceOffering(
            org_id=org.id, name="Cloud", code=f"CLD{uuid.uuid4().hex[:4]}",
        )
        session.add_all([goal, offering])
        await session.flush()

        opp = Opportunity(
            org_id=org.id, name=f"Deal {uuid.uuid4().hex[:6]}",
            account_id=acct.id, region_id=region.id,
            service_offering_id=offering.id,
            stage=OppStage.QUALIFYING, tcv_currency="USD", tcv_amount=1000,
            stage_changed_at=datetime.now(UTC),
            owner_user_id=owner.id,
            short_id=f"OPP-{uuid.uuid4().hex[:6].upper()}",
        )
        session.add(opp)
        await session.flush()
        made[attr] = {"goal": goal, "opp": opp}
    return made


@pytest.mark.asyncio
async def test_a_goal_tag_cannot_link_two_different_orgs(
    session, seeded_world, world
):
    async with session.begin_nested():
        bad = OpportunityGoalTag(
            org_id=seeded_world.org_a.id,
            opportunity_id=world["org_a"]["opp"].id,
            goal_id=world["org_b"]["goal"].id,
        )
        session.add(bad)
        with pytest.raises(IntegrityError) as exc:
            await session.flush()

    assert "fk_opportunity_goal_tags_goal_id_same_org" in str(exc.value), (
        f"refused, but not by the tenant FK: {exc.value}"
    )


@pytest.mark.asyncio
async def test_a_goal_tag_within_one_org_is_fine(session, seeded_world, world):
    opp_id = world["org_a"]["opp"].id
    tag = OpportunityGoalTag(
        org_id=seeded_world.org_a.id,
        opportunity_id=opp_id,
        goal_id=world["org_a"]["goal"].id,
    )
    session.add(tag)
    await session.flush()

    found = (
        await session.execute(
            select(OpportunityGoalTag)
            .where(OpportunityGoalTag.org_id == seeded_world.org_a.id)
            .where(OpportunityGoalTag.opportunity_id == opp_id)
        )
    ).scalar_one()
    assert found.goal_id == world["org_a"]["goal"].id


@pytest.mark.asyncio
async def test_the_tag_cannot_claim_an_org_neither_parent_belongs_to(
    session, seeded_world, world
):
    async with session.begin_nested():
        bad = OpportunityGoalTag(
            org_id=seeded_world.org_b.id,
            opportunity_id=world["org_a"]["opp"].id,
            goal_id=world["org_a"]["goal"].id,
        )
        session.add(bad)
        with pytest.raises(IntegrityError):
            await session.flush()


@pytest.mark.asyncio
async def test_an_import_row_cannot_attach_to_another_orgs_job(
    session, seeded_world
):
    from src.models.bulk_import import BulkImportJob, BulkImportRow

    from datetime import UTC, datetime

    job = BulkImportJob(
        org_id=seeded_world.org_a.id,
        entity_type="account",
        file_name="probe.csv",
        status="pending_review",
        uploaded_by_user_id=seeded_world.user_rep_a1.id,
        uploaded_at=datetime.now(UTC),
    )
    session.add(job)
    await session.flush()

    async with session.begin_nested():
        bad = BulkImportRow(
            org_id=seeded_world.org_b.id,
            job_id=job.id,
            row_number=1,
            raw_data={"name": "x"},
            status="pending_review",
        )
        session.add(bad)
        with pytest.raises(IntegrityError) as exc:
            await session.flush()

    assert "fk_bulk_import_rows_job_id_same_org" in str(exc.value), (
        f"refused, but not by the tenant FK: {exc.value}"
    )


@pytest.mark.asyncio
async def test_two_orgs_may_each_hold_the_same_digest_subscription(
    session, seeded_world
):
    from src.models.digest_subscription import DigestSubscription

    rows = [
        DigestSubscription(
            org_id=seeded_world.org_a.id,
            user_id=seeded_world.user_rep_a1.id,
            digest_type="daily",
            day_of_week=1, local_hour=8, user_timezone="UTC", is_active=True,
        ),
        DigestSubscription(
            org_id=seeded_world.org_a.id,
            user_id=seeded_world.user_rep_a2.id,
            digest_type="daily",
            day_of_week=1, local_hour=8, user_timezone="UTC", is_active=True,
        ),
    ]
    session.add_all(rows)
    await session.flush()

    async with session.begin_nested():
        dupe = DigestSubscription(
            org_id=seeded_world.org_a.id,
            user_id=seeded_world.user_rep_a1.id,
            digest_type="daily",
            day_of_week=2, local_hour=9, user_timezone="UTC", is_active=True,
        )
        session.add(dupe)
        with pytest.raises(IntegrityError):
            await session.flush()
