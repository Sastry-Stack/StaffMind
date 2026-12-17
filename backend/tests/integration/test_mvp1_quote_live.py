
from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from sqlalchemy import select

from src.models.action_intent import IntentStatus
from src.models.activity_transcript import Activity
from src.models.deal_assessment import DealAssessment
from src.models.quote import QuoteStatus
from src.models.service_offering import ServiceOffering
from src.services.action_engine import ActionEngine
from src.services.approval_request_service import ApprovalRequestService
from src.services.opportunity_service import OpportunityService
from src.services.quote_service import QuoteService

pytestmark = pytest.mark.integration


async def _offering(session, org_id):
    off = ServiceOffering(org_id=org_id, name="Q", code=f"Q-{uuid.uuid4().hex[:6]}")
    session.add(off)
    await session.flush()
    return off


async def _open_opp(session, actor_for, w, offering):
    return await OpportunityService(session, actor_for(w.user_rep_a1)).create(
        name=f"Prop-{uuid.uuid4().hex[:6]}",
        account_id=w.account_a1.id,
        service_offering_id=offering.id,
        region_id=w.region_a1.id,
        tcv_currency="USD",
        tcv_amount=Decimal("250000"),
        probability_pct=50,
        has_promise=True,
    )


async def _contact(session, org_id, account_id):
    from src.models.contact import Contact

    c = Contact(
        org_id=org_id, account_id=account_id, first_name="Dana",
        last_name="Buyer", email=f"dana-{uuid.uuid4().hex[:6]}@customer.test",
    )
    session.add(c)
    await session.flush()
    return c


@pytest.mark.asyncio
async def test_proposal_lifecycle_draft_send_reply_accept(
    session, seeded_world, actor_for, captured_emails
):
    w = seeded_world
    offering = await _offering(session, w.org_a.id)
    opp = await _open_opp(session, actor_for, w, offering)
    contact = await _contact(session, w.org_a.id, w.account_a1.id)
    rep = actor_for(w.user_rep_a1)

    svc = QuoteService(session, rep)

    quote = await svc.create_draft(
        opportunity_id=opp.id, amount=Decimal("250000"), currency="USD"
    )
    assert quote.status == QuoteStatus.DRAFT
    assert quote.version == 1
    assert quote.narrative

    intent = await svc.submit_send(quote_id=quote.id, to_contact_id=contact.id)
    assert intent.status == IntentStatus.PENDING_APPROVAL
    assert intent.approval_request_id is not None
    assert captured_emails == []
    assert (await svc.get(quote.id)).status == QuoteStatus.DRAFT

    await ApprovalRequestService(session, rep).approve(intent.approval_request_id)
    executed = await ActionEngine(session, rep).execute_approved(intent.id)
    assert executed.status == IntentStatus.EXECUTED
    assert len(captured_emails) == 1 and captured_emails[0]["to"] == contact.email
    assert (await svc.get(quote.id)).status == QuoteStatus.SENT

    await svc.record_customer_reply(
        quote_id=quote.id, note="Can you improve payment terms?", disposition="negotiating"
    )
    replies = (
        await session.execute(
            select(Activity).where(
                Activity.opportunity_id == opp.id,
                Activity.subject.like("Customer reply%"),
            )
        )
    ).scalars().all()
    assert len(replies) == 1
    assessment = (
        await session.execute(
            select(DealAssessment).where(
                DealAssessment.opportunity_id == opp.id,
                DealAssessment.trigger == "proposal_reply",
            )
        )
    ).scalars().first()
    assert assessment is not None

    accepted = await svc.accept(quote_id=quote.id)
    assert accepted.status == QuoteStatus.ACCEPTED
    await session.refresh(opp)
    assert opp.clm_request_id is not None
    assert opp.contract_status == "requested"


@pytest.mark.asyncio
async def test_submit_send_rejects_unconnected_recipient_before_approval(
    session, seeded_world, actor_for, captured_emails
):
    from src.core.exceptions import Validation
    from src.models.action_intent import ActionIntent

    w = seeded_world
    offering = await _offering(session, w.org_a.id)
    opp = await _open_opp(session, actor_for, w, offering)
    stranger = await _contact(session, w.org_a.id, w.account_a2.id)
    rep = actor_for(w.user_rep_a1)

    svc = QuoteService(session, rep)
    quote = await svc.create_draft(
        opportunity_id=opp.id, amount=Decimal("100000"), currency="USD",
        narrative="Proposal",
    )

    with pytest.raises(Validation):
        await svc.submit_send(quote_id=quote.id, to_contact_id=stranger.id)

    intents = (
        await session.execute(
            select(ActionIntent).where(ActionIntent.subject_id == opp.id)
        )
    ).scalars().all()
    assert intents == []
    assert captured_emails == []


@pytest.mark.asyncio
async def test_update_draft_edits_in_place(session, seeded_world, actor_for):
    w = seeded_world
    off = await _offering(session, w.org_a.id)
    opp = await _open_opp(session, actor_for, w, off)
    svc = QuoteService(session, actor_for(w.user_rep_a1))
    q = await svc.create_draft(
        opportunity_id=opp.id, amount=Decimal("100000"), currency="USD",
        narrative="original text",
    )
    edited = await svc.update_draft(
        quote_id=q.id, amount=Decimal("120000"), currency="EUR",
        narrative="revised proposal text",
    )
    assert str(edited.amount) == "120000" and edited.currency == "EUR"
    assert edited.narrative == "revised proposal text"
    regen = await svc.update_draft(quote_id=q.id, narrative="")
    assert regen.narrative and regen.narrative != "revised proposal text"


async def test_preview_narrative_generates_without_persisting(
    session, seeded_world, actor_for
):
    from sqlalchemy import func, select as _select
    from src.models.quote import Quote

    w = seeded_world
    off = await _offering(session, w.org_a.id)
    opp = await _open_opp(session, actor_for, w, off)
    svc = QuoteService(session, actor_for(w.user_rep_a1))
    before = (await session.execute(
        _select(func.count(Quote.id)).where(Quote.opportunity_id == opp.id)
    )).scalar_one()
    text = await svc.preview_narrative(
        opportunity_id=opp.id, amount=Decimal("175000"), currency="USD",
    )
    assert text and opp.name in text and "175,000" in text
    after = (await session.execute(
        _select(func.count(Quote.id)).where(Quote.opportunity_id == opp.id)
    )).scalar_one()
    assert after == before


async def test_update_rejects_non_draft(session, seeded_world, actor_for):
    from src.core.exceptions import Validation
    from src.models.quote import QuoteStatus

    w = seeded_world
    off = await _offering(session, w.org_a.id)
    opp = await _open_opp(session, actor_for, w, off)
    svc = QuoteService(session, actor_for(w.user_rep_a1))
    q = await svc.create_draft(
        opportunity_id=opp.id, amount=Decimal("100000"), currency="USD",
        narrative="x",
    )
    q.status = QuoteStatus.SENT
    await session.flush()
    with pytest.raises(Validation):
        await svc.update_draft(quote_id=q.id, amount=Decimal("999"))


async def test_quote_reads_are_opportunity_scoped(session, seeded_world, actor_for):
    from src.core.exceptions import NotFound

    w = seeded_world
    offering = await _offering(session, w.org_a.id)
    opp = await _open_opp(session, actor_for, w, offering)
    quote = await QuoteService(session, actor_for(w.user_rep_a1)).create_draft(
        opportunity_id=opp.id,
        amount=Decimal("100000"),
        currency="USD",
        narrative="Scoped proposal",
    )

    foreign_svc = QuoteService(session, actor_for(w.user_pre_sales_a2))
    with pytest.raises(NotFound):
        await foreign_svc.get(quote.id)
    with pytest.raises(NotFound):
        await foreign_svc.accept(quote_id=quote.id)
    with pytest.raises(NotFound):
        await foreign_svc.decline(quote_id=quote.id)
    with pytest.raises(NotFound):
        await foreign_svc.record_customer_reply(quote_id=quote.id, note="hi")

    got = await QuoteService(session, actor_for(w.user_rep_a1)).get(quote.id)
    assert got.id == quote.id


@pytest.mark.asyncio
async def test_quote_list_is_opportunity_scoped(session, seeded_world, actor_for):
    from src.core.exceptions import NotFound

    w = seeded_world
    offering = await _offering(session, w.org_a.id)
    opp = await _open_opp(session, actor_for, w, offering)
    svc = QuoteService(session, actor_for(w.user_rep_a1))
    q1 = await svc.create_draft(
        opportunity_id=opp.id, amount=Decimal("100000"), currency="USD",
        narrative="v1",
    )
    q2 = await svc.create_draft(
        opportunity_id=opp.id, amount=Decimal("120000"), currency="USD",
        narrative="v2",
    )
    rows = await svc.list_for_opportunity(opp.id)
    assert [q.id for q in rows] == [q2.id, q1.id]

    with pytest.raises(NotFound):
        await QuoteService(session, actor_for(w.user_pre_sales_a2)).list_for_opportunity(opp.id)


async def test_discard_draft_hides_it_from_the_deal(session, seeded_world, actor_for):
    from sqlalchemy import select as _select

    from src.models.quote import Quote

    w = seeded_world
    off = await _offering(session, w.org_a.id)
    opp = await _open_opp(session, actor_for, w, off)
    svc = QuoteService(session, actor_for(w.user_rep_a1))
    q = await svc.create_draft(
        opportunity_id=opp.id, amount=Decimal("100000"), currency="USD",
        narrative="Drafted by mistake.",
    )

    await svc.discard_draft(quote_id=q.id)

    assert await svc.list_for_opportunity(opp.id) == []
    with pytest.raises(Exception):
        await svc.get(q.id)
    row = (
        await session.execute(_select(Quote).where(Quote.id == q.id))
    ).scalar_one()
    assert row.is_deleted is True
    assert row.deleted_at is not None
    assert row.deleted_by == w.user_rep_a1.id
    assert (await svc.get(q.id, include_discarded=True)).id == q.id


async def test_discard_refuses_a_sent_proposal(
    session, seeded_world, actor_for, captured_emails
):
    w = seeded_world
    off = await _offering(session, w.org_a.id)
    opp = await _open_opp(session, actor_for, w, off)
    svc = QuoteService(session, actor_for(w.user_rep_a1))
    q = await svc.create_draft(
        opportunity_id=opp.id, amount=Decimal("100000"), currency="USD",
        narrative="Real proposal.",
    )
    q.status = QuoteStatus.SENT
    await session.flush()

    with pytest.raises(Exception) as exc:
        await svc.discard_draft(quote_id=q.id)
    assert "negotiation history" in str(exc.value).lower() or "draft" in str(exc.value).lower()

    assert [x.id for x in await svc.list_for_opportunity(opp.id)] == [q.id]


async def test_discarding_leaves_the_other_versions_alone(
    session, seeded_world, actor_for
):
    w = seeded_world
    off = await _offering(session, w.org_a.id)
    opp = await _open_opp(session, actor_for, w, off)
    svc = QuoteService(session, actor_for(w.user_rep_a1))
    v1 = await svc.create_draft(
        opportunity_id=opp.id, amount=Decimal("100000"), currency="USD",
        narrative="v1",
    )
    v2 = await svc.create_draft(
        opportunity_id=opp.id, amount=Decimal("120000"), currency="USD",
        narrative="v2",
    )
    assert v2.version == 2

    await svc.discard_draft(quote_id=v2.id)

    remaining = await svc.list_for_opportunity(opp.id)
    assert [x.id for x in remaining] == [v1.id]
    assert remaining[0].version == 1
