
from __future__ import annotations

import uuid
from datetime import date, timedelta
from decimal import Decimal

import pytest

from src.core.exceptions import Validation
from src.services.lead_service import LeadService
from src.services.opportunity_service import OpportunityService

pytestmark = pytest.mark.integration


@pytest.fixture
async def offering_a(session, seeded_world):
    from src.models.service_offering import ServiceOffering

    off = ServiceOffering(
        org_id=seeded_world.org_a.id, name="Agg", code=f"AGG-{uuid.uuid4().hex[:6]}"
    )
    session.add(off)
    await session.flush()
    return off


@pytest.fixture
async def book(session, seeded_world, actor_for, offering_a):
    from src.models.opportunity import OppStage

    svc = OpportunityService(session, actor_for(seeded_world.user_exec_a))
    made = []
    plan = [
        (seeded_world.account_a1, seeded_world.region_a1, "USD", "100000", 50),
        (seeded_world.account_a1, seeded_world.region_a1, "USD", "250000", 30),
        (seeded_world.account_a1, seeded_world.region_a1, "EUR", "80000", 40),
        (seeded_world.account_a2, seeded_world.region_a2, "USD", "500000", 60),
    ]
    for account, region, ccy, amount, prob in plan:
        made.append(
            await svc.create(
                name=f"Agg-{uuid.uuid4().hex[:8]}",
                account_id=account.id,
                service_offering_id=offering_a.id,
                region_id=region.id,
                tcv_currency=ccy,
                tcv_amount=Decimal(amount),
                probability_pct=prob,
                has_promise=True,
                expected_close_date=date.today() + timedelta(days=45),
            )
        )
    await svc.change_stage(made[0].id, new_stage=OppStage.DEVELOPING)
    return made


class TestItAgreesWithTheListItSummarizes:
    @pytest.mark.asyncio
    async def test_the_total_count_equals_the_lists_total(
        self, session, seeded_world, actor_for, book
    ):
        svc = OpportunityService(session, actor_for(seeded_world.user_exec_a))
        _, total = await svc.list(limit=1)
        summary = await svc.summarize(group_by="stage")
        assert summary["totals"]["count"] == total

    @pytest.mark.asyncio
    async def test_a_filter_narrows_both_the_same_way(
        self, session, seeded_world, actor_for, book
    ):
        svc = OpportunityService(session, actor_for(seeded_world.user_exec_a))
        _, total = await svc.list(account_id=seeded_world.account_a1.id, limit=1)
        summary = await svc.summarize(
            group_by="stage", account_id=seeded_world.account_a1.id
        )
        assert summary["totals"]["count"] == total == 3

    @pytest.mark.asyncio
    async def test_the_buckets_add_up_to_the_total(
        self, session, seeded_world, actor_for, book
    ):
        svc = OpportunityService(session, actor_for(seeded_world.user_exec_a))
        summary = await svc.summarize(group_by="stage")
        assert sum(r["count"] for r in summary["rows"]) == summary["totals"]["count"]


class TestD27GroupingByAccountAndRegion:

    @pytest.mark.asyncio
    async def test_grouping_by_account_names_the_customers(
        self, session, seeded_world, actor_for, book
    ):
        svc = OpportunityService(session, actor_for(seeded_world.user_exec_a))
        summary = await svc.summarize(group_by="account")
        labels = {r["bucket"] for r in summary["rows"]}
        assert {"A1 Inc", "A2 Inc"} <= labels
        assert summary["bucket_count"] >= 2

    @pytest.mark.asyncio
    async def test_an_account_bucket_cites_the_account_it_names(
        self, session, seeded_world, actor_for, book
    ):
        svc = OpportunityService(session, actor_for(seeded_world.user_exec_a))
        summary = await svc.summarize(group_by="account")
        row = next(r for r in summary["rows"] if r["bucket"] == "A1 Inc")
        assert row["cite"] == f"account:{seeded_world.account_a1.id}"

    @pytest.mark.asyncio
    async def test_grouping_by_region_names_the_regions(
        self, session, seeded_world, actor_for, book
    ):
        svc = OpportunityService(session, actor_for(seeded_world.user_exec_a))
        summary = await svc.summarize(group_by="region")
        assert {"A-Region-1", "A-Region-2"} <= {r["bucket"] for r in summary["rows"]}

    @pytest.mark.asyncio
    async def test_an_unsupported_dimension_is_refused_by_name(
        self, session, seeded_world, actor_for, book
    ):
        svc = OpportunityService(session, actor_for(seeded_world.user_exec_a))
        with pytest.raises(Validation) as err:
            await svc.summarize(group_by="industry")
        assert "industry" in str(err.value)
        assert "account" in str(err.value)


class TestMoneyIsNeverAddedAcrossCurrencies:
    @pytest.mark.asyncio
    async def test_a_two_currency_account_reports_two_numbers(
        self, session, seeded_world, actor_for, book
    ):
        svc = OpportunityService(session, actor_for(seeded_world.user_exec_a))
        summary = await svc.summarize(group_by="account")
        row = next(r for r in summary["rows"] if r["bucket"] == "A1 Inc")
        assert set(row["tcv_by_currency"]) == {"EUR", "USD"}
        assert row["tcv_by_currency"]["USD"] == "350000.00"
        assert row["tcv_by_currency"]["EUR"] == "80000.00"
        assert "NOT converted" in summary["fx_note"]

    @pytest.mark.asyncio
    async def test_the_weighted_value_comes_from_the_formula_library(
        self, session, seeded_world, actor_for, book
    ):
        from src.services import revenue_formulas as rf

        svc = OpportunityService(session, actor_for(seeded_world.user_exec_a))
        summary = await svc.summarize(group_by="account")
        row = next(r for r in summary["rows"] if r["bucket"] == "A2 Inc")
        expected = rf.weighted_pipeline([(Decimal("500000"), 60)])
        assert row["weighted_by_currency"]["USD"] == str(expected)

    @pytest.mark.asyncio
    async def test_weighting_can_be_skipped(
        self, session, seeded_world, actor_for, book
    ):
        svc = OpportunityService(session, actor_for(seeded_world.user_exec_a))
        summary = await svc.summarize(group_by="stage", include_weighted=False)
        assert all("weighted_by_currency" not in r for r in summary["rows"])


class TestTheEstimateAndTheClosedAmountAreDifferentNumbers:

    @pytest.mark.asyncio
    async def test_a_won_deal_books_what_it_captured_not_its_estimate(
        self, session, seeded_world, actor_for, offering_a
    ):
        from src.models.user import User, UserRole

        mgr = User(
            org_id=seeded_world.org_a.id,
            email=f"mgr-{uuid.uuid4().hex[:6]}@example.com",
            first_name="Mgr", last_name="A", role=UserRole.SALES_MANAGER,
            region_id=seeded_world.region_a1.id,
        )
        session.add(mgr)
        await session.flush()
        svc = OpportunityService(session, actor_for(mgr))
        opp = await svc.create(
            name=f"Won-{uuid.uuid4().hex[:8]}",
            account_id=seeded_world.account_a1.id,
            service_offering_id=offering_a.id,
            region_id=seeded_world.region_a1.id,
            tcv_currency="USD",
            tcv_amount=Decimal("200000"),
            probability_pct=50,
            expected_close_date=date.today() + timedelta(days=10),
        )
        await svc.close_won(
            opp.id, provisional=True, won_amount=Decimal("175000"),
            won_currency="USD",
        )
        summary = await svc.summarize(
            group_by="account", account_id=seeded_world.account_a1.id
        )
        row = summary["rows"][0]
        assert row["tcv_by_currency"]["USD"] == "200000.00"
        assert row["booked_by_currency"]["USD"] == "175000.00"
        assert row["won_count"] == 1

    @pytest.mark.asyncio
    async def test_a_pipeline_breakdown_grows_no_closed_amount_column(
        self, session, seeded_world, actor_for, book
    ):
        svc = OpportunityService(session, actor_for(seeded_world.user_exec_a))
        summary = await svc.summarize(group_by="stage")
        assert all("booked_by_currency" not in r for r in summary["rows"])
        assert "booked_by_currency" not in summary["totals"]


class TestD26TruncationIsDeclared:
    @pytest.mark.asyncio
    async def test_a_capped_row_list_still_reports_every_group(
        self, session, seeded_world, actor_for, book
    ):
        svc = OpportunityService(session, actor_for(seeded_world.user_exec_a))
        full = await svc.summarize(group_by="account")
        capped = await svc.summarize(group_by="account", max_buckets=1)
        assert len(capped["rows"]) == 1
        assert capped["truncated"] is True
        assert capped["bucket_count"] == full["bucket_count"]
        assert capped["totals"] == full["totals"]

    @pytest.mark.asyncio
    async def test_an_uncapped_summary_claims_nothing(
        self, session, seeded_world, actor_for, book
    ):
        svc = OpportunityService(session, actor_for(seeded_world.user_exec_a))
        summary = await svc.summarize(group_by="account")
        assert "truncated" not in summary
        assert "full population" in summary["basis"]


class TestScopeRidesTheService:
    @pytest.mark.asyncio
    async def test_a_region_scoped_reader_sees_only_their_region(
        self, session, seeded_world, actor_for, book
    ):
        scoped = OpportunityService(
            session, actor_for(seeded_world.user_pre_sales_a2)
        )
        summary = await scoped.summarize(group_by="account")
        labels = {r["bucket"] for r in summary["rows"]}
        assert "A1 Inc" not in labels
        assert summary["totals"]["count"] == 1

    @pytest.mark.asyncio
    async def test_a_restricted_partner_sees_only_allowed_accounts(
        self, session, seeded_world, actor_for, book
    ):
        rp = OpportunityService(session, actor_for(seeded_world.user_rp))
        summary = await rp.summarize(group_by="account")
        assert {r["bucket"] for r in summary["rows"]} == {"A1 Inc"}

    @pytest.mark.asyncio
    async def test_another_orgs_deals_are_never_counted(
        self, session, seeded_world, actor_for, book
    ):
        from src.services.base import ActorContext

        other = OpportunityService(
            session,
            ActorContext(
                org_id=seeded_world.org_b.id,
                user_id=uuid.uuid4(),
                role="exec",
                region_id=seeded_world.region_b1.id,
                is_restricted_partner=False,
            ),
        )
        summary = await other.summarize(group_by="account")
        assert summary["totals"]["count"] == 0
        assert summary["rows"] == []


class TestUnknownFiltersAreRefused:
    @pytest.mark.asyncio
    async def test_a_misspelled_filter_does_not_silently_widen_the_answer(
        self, session, seeded_world, actor_for, book
    ):
        svc = OpportunityService(session, actor_for(seeded_world.user_exec_a))
        with pytest.raises(Validation) as err:
            await svc.summarize(group_by="stage", accountid=seeded_world.account_a1.id)
        assert "accountid" in str(err.value)


class TestLeads:
    @pytest.fixture
    async def leads(self, session, seeded_world, actor_for):
        from src.models.lead_source import LeadSource

        for code in ("webinar", "referral"):
            session.add(
                LeadSource(org_id=seeded_world.org_a.id, code=code, label=code)
            )
        await session.flush()
        svc = LeadService(session, actor_for(seeded_world.user_exec_a))
        made = [
            await svc.create(
                subject=f"Lead-A-{uuid.uuid4().hex[:8]}",
                source_channel="webinar",
                region_id=seeded_world.region_a1.id,
                account_id=seeded_world.account_a1.id,
                estimated_value=Decimal("40000"),
                currency="USD",
            ),
            await svc.create(
                subject=f"Lead-B-{uuid.uuid4().hex[:8]}",
                source_channel="referral",
                region_id=seeded_world.region_a1.id,
                company_name="Brand New Co",
                estimated_value=Decimal("15000"),
                currency="USD",
            ),
        ]
        return made

    @pytest.mark.asyncio
    async def test_the_total_equals_the_lists_total(
        self, session, seeded_world, actor_for, leads
    ):
        svc = LeadService(session, actor_for(seeded_world.user_exec_a))
        _, total = await svc.list(limit=1)
        summary = await svc.summarize(group_by="status")
        assert summary["totals"]["count"] == total

    @pytest.mark.asyncio
    async def test_a_net_new_company_lead_is_its_own_bucket_not_a_hole(
        self, session, seeded_world, actor_for, leads
    ):
        svc = LeadService(session, actor_for(seeded_world.user_exec_a))
        summary = await svc.summarize(group_by="account")
        labels = {r["bucket"] for r in summary["rows"]}
        assert "(net-new company)" in labels
        assert "A1 Inc" in labels

    @pytest.mark.asyncio
    async def test_grouping_by_source_channel(
        self, session, seeded_world, actor_for, leads
    ):
        svc = LeadService(session, actor_for(seeded_world.user_exec_a))
        summary = await svc.summarize(group_by="source_channel")
        assert {"webinar", "referral"} <= {r["bucket"] for r in summary["rows"]}

    @pytest.mark.asyncio
    async def test_terminal_visibility_carries_across(
        self, session, seeded_world, actor_for, leads
    ):
        svc = LeadService(session, actor_for(seeded_world.user_exec_a))
        plain = await svc.summarize(group_by="status")
        with_history = await svc.summarize(group_by="status", include_terminal=True)
        _, total = await svc.list(include_terminal=True, limit=1)
        assert with_history["totals"]["count"] == total
        assert with_history["totals"]["count"] >= plain["totals"]["count"]

    @pytest.mark.asyncio
    async def test_an_unsupported_lead_dimension_is_refused(
        self, session, seeded_world, actor_for, leads
    ):
        svc = LeadService(session, actor_for(seeded_world.user_exec_a))
        with pytest.raises(Validation):
            await svc.summarize(group_by="stage")
