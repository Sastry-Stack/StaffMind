"""Live-Postgres integration tests — the composable read tools.

`find_records` and `summarize_records` replace a nested LLM planner that chose
between ten hard-coded query shapes and returned NOTHING for anything outside
them — a refusal the turn then reported as "there is nothing to report", so a
question the data could answer looked like a question the data had no answer to.

What has to be true of them:

  * every row carries a citation whose id identifies the record its chip opens;
  * a filter is applied or REFUSED BY NAME, never silently dropped;
  * an empty result says so, and is distinguishable from a refusal;
  * a page of results never passes for the whole set;
  * they see exactly what the asking user may see, and nothing else.

The last one carries the most risk in the whole plan: a general query tool is
precisely the thing most likely to leak another tenant's pipeline, and adding a
tool adds ZERO isolation coverage by default. `TestEveryToolIsScopeChecked`
closes that by construction — a new tool fails it until its scope case exists.
"""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from decimal import Decimal
from typing import ClassVar

import pytest

from src.core.exceptions import Validation
from src.services.agent_read_tools import AgentReadTools
from src.services.opportunity_service import OpportunityService

pytestmark = pytest.mark.integration


@pytest.fixture
async def offering_a(session, seeded_world):
    from src.models.service_offering import ServiceOffering

    off = ServiceOffering(
        org_id=seeded_world.org_a.id, name="Cmp", code=f"CMP-{uuid.uuid4().hex[:6]}"
    )
    session.add(off)
    await session.flush()
    return off


@pytest.fixture
async def book(session, seeded_world, actor_for, offering_a):
    """Deals in BOTH regions, so a scoped reader has something to not see."""
    svc = OpportunityService(session, actor_for(seeded_world.user_exec_a))
    made = []
    for account, region, amount in (
        (seeded_world.account_a1, seeded_world.region_a1, "100000"),
        (seeded_world.account_a1, seeded_world.region_a1, "600000"),
        (seeded_world.account_a2, seeded_world.region_a2, "300000"),
    ):
        made.append(
            await svc.create(
                name=f"Cmp-{uuid.uuid4().hex[:8]}",
                account_id=account.id,
                service_offering_id=offering_a.id,
                region_id=region.id,
                tcv_currency="USD",
                tcv_amount=Decimal(amount),
                probability_pct=50,
                has_promise=True,
                expected_close_date=date.today() + timedelta(days=30),
            )
        )
    return made


@pytest.fixture
async def user_exec_b(session, seeded_world):
    """A real user in the OTHER org — `staffmind_sessions.user_id` is a real
    foreign key, so a fabricated stranger cannot even open a session."""
    from src.models.user import User, UserRole

    u = User(
        org_id=seeded_world.org_b.id,
        email=f"exec-b-{uuid.uuid4().hex[:6]}@example.com",
        first_name="Exec", last_name="B", role=UserRole.EXEC,
        region_id=seeded_world.region_b1.id,
    )
    session.add(u)
    await session.flush()
    return u


@pytest.fixture
def tools(session, seeded_world, actor_for):
    return AgentReadTools(session, actor_for(seeded_world.user_exec_a))


class TestFindRecords:
    @pytest.mark.asyncio
    async def test_every_row_cites_the_record_it_names(self, tools, book):
        rows = await tools._tool_find_records({"entity": "opportunities"})
        real = {str(o.id) for o in book}
        for row in rows:
            if row.get("non_evidence"):
                continue
            kind, _, ident = row["cite"].partition(":")
            assert kind == "opportunity"
            assert ident in real
            # The label is the record's own name, which is what the chip shows.
            assert row["label"]

    @pytest.mark.asyncio
    async def test_a_filter_actually_narrows_the_result(self, tools, book, seeded_world):
        rows = await tools._tool_find_records(
            {
                "entity": "opportunities",
                "filters": {"account_id": str(seeded_world.account_a2.id)},
            }
        )
        assert len([r for r in rows if not r.get("non_evidence")]) == 1

    @pytest.mark.asyncio
    async def test_a_money_window_is_applied_not_ignored(self, tools, book):
        # D17's failure was filters advertised to the planner and never read by
        # the executor, so every such question returned the same arbitrary deals.
        rows = await tools._tool_find_records(
            {"entity": "opportunities", "filters": {"tcv_min": "500000"}}
        )
        real = [r for r in rows if not r.get("non_evidence")]
        assert len(real) == 1

    @pytest.mark.asyncio
    async def test_an_unknown_filter_is_refused_rather_than_dropped(self, tools, book):
        with pytest.raises(Validation) as err:
            await tools._tool_find_records(
                {"entity": "opportunities", "filters": {"customer": "A1 Inc"}}
            )
        assert "customer" in str(err.value)

    @pytest.mark.asyncio
    async def test_an_unknown_sort_is_refused_by_name(self, tools, book):
        with pytest.raises(Validation) as err:
            await tools._tool_find_records(
                {"entity": "opportunities", "sort": "profitability"}
            )
        assert "profitability" in str(err.value)

    @pytest.mark.asyncio
    async def test_an_empty_result_is_an_answer_not_a_scope_refusal(self, tools, book):
        rows = await tools._tool_find_records(
            {"entity": "opportunities", "filters": {"tcv_min": "99000000"}}
        )
        assert len(rows) == 1
        assert rows[0]["non_evidence"] is True
        assert "empty result, not a missing capability" in rows[0]["detail"]
        # Nothing citable came back — so a claim cannot be dressed in a source.
        assert rows[0]["cite"].startswith("find_records:")

    @pytest.mark.asyncio
    async def test_a_page_never_passes_for_the_whole_set(self, tools, book):
        rows = await tools._tool_find_records({"entity": "opportunities", "limit": 1})
        # The TRUNCATION disclosure specifically — other non-evidence rows
        # (the ownership caveat) legitimately sit beside it.
        more = next(r for r in rows if r.get("cite") == "find_records:more")
        assert "3" in more["label"]
        assert more["non_evidence"] is True
        assert len([r for r in rows if not r.get("non_evidence")]) == 1

    @pytest.mark.asyncio
    async def test_a_complete_result_carries_no_disclosure(self, tools, book):
        rows = await tools._tool_find_records({"entity": "opportunities"})
        assert all(r.get("cite") != "find_records:more" for r in rows)

    @pytest.mark.asyncio
    async def test_leads_are_the_same_instrument(
        self, session, seeded_world, actor_for, tools
    ):
        from src.models.lead_source import LeadSource
        from src.services.lead_service import LeadService

        session.add(
            LeadSource(org_id=seeded_world.org_a.id, code="webinar", label="Webinar")
        )
        await session.flush()
        lead = await LeadService(
            session, actor_for(seeded_world.user_exec_a)
        ).create(
            subject=f"Cmp-lead-{uuid.uuid4().hex[:8]}",
            source_channel="webinar",
            region_id=seeded_world.region_a1.id,
            account_id=seeded_world.account_a1.id,
        )
        rows = await tools._tool_find_records({"entity": "leads"})
        assert any(r["cite"] == f"lead:{lead.id}" for r in rows)

    @pytest.mark.asyncio
    async def test_an_unknown_entity_is_refused(self, tools):
        with pytest.raises(Validation) as err:
            await tools._tool_find_records({"entity": "contracts"})
        assert "contracts" in str(err.value)


class TestSummarizeRecords:
    @pytest.mark.asyncio
    async def test_it_breaks_down_by_account_and_cites_the_accounts(
        self, tools, book, seeded_world
    ):
        rows = await tools._tool_summarize_records(
            {"entity": "opportunities", "group_by": "account"}
        )
        cites = {r["cite"] for r in rows}
        assert f"account:{seeded_world.account_a1.id}" in cites
        assert f"account:{seeded_world.account_a2.id}" in cites

    @pytest.mark.asyncio
    async def test_a_computed_bucket_does_not_pretend_to_be_a_record(
        self, tools, book
    ):
        # A stage bucket has no page to open. Borrowing a member deal's id so
        # the chip looked clickable would land the reader on one arbitrary
        # deal — D28 with a friendlier face.
        rows = await tools._tool_summarize_records(
            {"entity": "opportunities", "group_by": "stage"}
        )
        assert all(
            r["cite"].startswith("group:")
            for r in rows
            if not r.get("non_evidence")
        )

    @pytest.mark.asyncio
    async def test_the_grand_total_is_always_present(self, tools, book):
        rows = await tools._tool_summarize_records(
            {"entity": "opportunities", "group_by": "stage"}
        )
        total = next(r for r in rows if "__total__" in r["cite"])
        assert "3 deals" in total["detail"]
        assert "full matching population, not a sample" in total["detail"]

    @pytest.mark.asyncio
    async def test_a_filtered_summary_says_what_it_counted(
        self, tools, book, seeded_world
    ):
        # A number with no statement of its population is the shape of every
        # confidently wrong answer on this register.
        rows = await tools._tool_summarize_records(
            {
                "entity": "opportunities",
                "group_by": "stage",
                "filters": {"account_id": str(seeded_world.account_a1.id)},
            }
        )
        total = next(r for r in rows if "__total__" in r["cite"])
        assert "2 deals" in total["detail"]
        assert "account_id=" in total["detail"]

    @pytest.mark.asyncio
    async def test_an_unsupported_dimension_is_refused_by_name(self, tools, book):
        with pytest.raises(Validation) as err:
            await tools._tool_summarize_records(
                {"entity": "opportunities", "group_by": "industry"}
            )
        assert "industry" in str(err.value)

    @pytest.mark.asyncio
    async def test_a_lead_dimension_is_refused_on_deals(self, tools, book):
        # The schema cannot express "these choices depend on that argument",
        # so the executor has to refuse the mismatch by name.
        with pytest.raises(Validation):
            await tools._tool_summarize_records(
                {"entity": "opportunities", "group_by": "mql_status"}
            )

    @pytest.mark.asyncio
    async def test_the_default_dimension_needs_no_argument(self, tools, book):
        rows = await tools._tool_summarize_records({"entity": "opportunities"})
        assert any("Grouped by stage" in r["detail"] for r in rows)


class TestAFirstPersonQuestionIsNotAnswerdAboutEveryone:
    """The defect a live run caught, and the two halves of its fix.

    A rep who owned NO leads asked "how many leads do I have". `leads_query`
    honestly returned nothing, the model fell back to `summarize_records`,
    which has no notion of "mine", and the answer read: "Your Leads - 15 of
    your leads ... start working through your 15 new leads". Every number was
    real. Not one of them was theirs.

    Half one is the filter: the model can now say `owner_user_id: "me"`.
    Half two is the safety net, because a fix that depends on the model
    remembering to use it is not a fix: when NO owner filter was applied, the
    rows say so in terms the model cannot round off.
    """

    @pytest.mark.asyncio
    async def test_me_filters_to_the_person_asking(
        self, session, seeded_world, actor_for, book
    ):
        # Every deal in `book` belongs to the exec; the rep owns none.
        rep = AgentReadTools(session, actor_for(seeded_world.user_rep_a1))
        rows = await rep._tool_find_records(
            {"entity": "opportunities", "filters": {"owner_user_id": "me"}}
        )
        assert all(r.get("non_evidence") for r in rows), (
            "the rep owns none of these deals, so nothing citable may come back"
        )

    @pytest.mark.asyncio
    async def test_without_an_owner_filter_the_rows_say_whose_they_are(
        self, tools, book
    ):
        rows = await tools._tool_find_records({"entity": "opportunities"})
        note = next(
            (r for r in rows if r.get("cite") == "tool_scope:population"), None
        )
        assert note is not None, "an unowned population must declare itself"
        assert "not only yours" in note["label"]
        assert 'owner_user_id="me"' in note["detail"]
        assert note["non_evidence"] is True

    @pytest.mark.asyncio
    async def test_an_owned_query_carries_no_such_caveat(
        self, session, seeded_world, actor_for, book
    ):
        # The caveat exists to prevent a mislabel. When the filter IS the
        # label, repeating it would train the reader to skip caveats.
        exec_tools = AgentReadTools(session, actor_for(seeded_world.user_exec_a))
        rows = await exec_tools._tool_find_records(
            {"entity": "opportunities", "filters": {"owner_user_id": "me"}}
        )
        assert all(r.get("cite") != "tool_scope:population" for r in rows)

    @pytest.mark.asyncio
    async def test_a_summary_declares_it_too(self, tools, book):
        rows = await tools._tool_summarize_records(
            {"entity": "opportunities", "group_by": "stage"}
        )
        assert any(r.get("cite") == "tool_scope:population" for r in rows)

    @pytest.mark.asyncio
    async def test_the_caveat_never_displaces_the_truncation_disclosure(
        self, tools, book
    ):
        # The scope note is appended to the same list. Counting rows AFTER it
        # would make a page look one record longer and could hide the
        # truncation notice it sits beside.
        rows = await tools._tool_find_records({"entity": "opportunities", "limit": 1})
        assert any(r.get("cite") == "find_records:more" for r in rows)
        assert any(r.get("cite") == "tool_scope:population" for r in rows)

    @pytest.mark.asyncio
    async def test_an_empty_result_needs_no_ownership_caveat(self, tools, book):
        # Nothing matched, so there is no population to mislabel.
        rows = await tools._tool_find_records(
            {"entity": "opportunities", "filters": {"tcv_min": "99000000"}}
        )
        assert all(r.get("cite") != "tool_scope:population" for r in rows)


class TestFilteringByANameRatherThanAnId:
    """D34, raised by the org: offerings in UAT and prod are wide.

    `service_offering_id`, `region_id` and `owner_user_id` all want a uuid, and
    nothing in the tool surface produced one. The model could discover ids by
    summarizing by that dimension - which works - but a summary keeps only the
    50 largest groups, so a low-volume offering in a wide catalogue was simply
    unfilterable, and the answer covered everything instead.
    """

    @pytest.mark.asyncio
    async def test_an_offering_can_be_named(self, tools, book, offering_a):
        rows = await tools._tool_find_records(
            {
                "entity": "opportunities",
                "filters": {"service_offering_id": offering_a.name},
            }
        )
        assert [r for r in rows if not r.get("non_evidence")], (
            "naming the offering must return its deals, not nothing"
        )

    @pytest.mark.asyncio
    async def test_a_named_offering_narrows_like_an_id_would(
        self, session, seeded_world, actor_for, tools, book, offering_a
    ):
        from src.models.service_offering import ServiceOffering

        other = ServiceOffering(
            org_id=seeded_world.org_a.id,
            name=f"Untouched-{uuid.uuid4().hex[:6]}",
            code=f"UT-{uuid.uuid4().hex[:6]}",
        )
        session.add(other)
        await session.flush()
        rows = await tools._tool_find_records(
            {"entity": "opportunities", "filters": {"service_offering_id": other.name}}
        )
        # A real offering with no deals: an empty RESULT, not a refusal.
        assert all(r.get("non_evidence") for r in rows)
        assert any("No deals match" in (r.get("label") or "") for r in rows)

    @pytest.mark.asyncio
    async def test_an_id_still_works_unchanged(self, tools, book, offering_a):
        rows = await tools._tool_find_records(
            {
                "entity": "opportunities",
                "filters": {"service_offering_id": str(offering_a.id)},
            }
        )
        assert [r for r in rows if not r.get("non_evidence")]

    @pytest.mark.asyncio
    async def test_a_misspelled_name_resolves_and_says_so(
        self, session, seeded_world, actor_for, tools, book
    ):
        from src.models.service_offering import ServiceOffering

        named = ServiceOffering(
            org_id=seeded_world.org_a.id, name="Cloud Migration",
            code=f"CM-{uuid.uuid4().hex[:6]}",
        )
        session.add(named)
        await session.flush()
        rows = await tools._tool_summarize_records(
            {
                "entity": "opportunities",
                "group_by": "stage",
                "filters": {"service_offering_id": "Cloud Migraton"},
            }
        )
        note = next(
            (r for r in rows if r.get("cite") == "name_match:service_offering_id"), None
        )
        assert note is not None, "a swapped name must never be silent"
        assert "Cloud Migration" in note["detail"]
        assert note["non_evidence"] is True
        assert rows[0] is note, "the caveat must lead, before any number"

    @pytest.mark.asyncio
    async def test_a_name_meaning_two_things_refuses_and_names_them(
        self, session, seeded_world, actor_for, tools, book
    ):
        from src.models.service_offering import ServiceOffering

        for label in ("Data Engineering", "Database Services"):
            session.add(
                ServiceOffering(
                    org_id=seeded_world.org_a.id, name=label,
                    code=f"D-{uuid.uuid4().hex[:6]}",
                )
            )
        await session.flush()
        with pytest.raises(Validation) as err:
            await tools._tool_find_records(
                {"entity": "opportunities", "filters": {"service_offering_id": "Data"}}
            )
        # Refused WITH the candidates, so the model can ask rather than guess.
        assert "Data Engineering" in str(err.value)
        assert "Database Services" in str(err.value)

    @pytest.mark.asyncio
    async def test_a_name_matching_nothing_is_refused_not_ignored(self, tools, book):
        # The dangerous failure is a dropped filter: the query still runs and
        # the whole population comes back wearing a narrow question's label.
        with pytest.raises(Validation) as err:
            await tools._tool_find_records(
                {
                    "entity": "opportunities",
                    "filters": {"service_offering_id": "Zzyzx Holdings"},
                }
            )
        assert "matches nothing" in str(err.value)

    @pytest.mark.asyncio
    async def test_a_region_can_be_named(self, tools, book, seeded_world):
        rows = await tools._tool_summarize_records(
            {
                "entity": "opportunities",
                "group_by": "account",
                "filters": {"region_id": seeded_world.region_a1.name},
            }
        )
        total = next(r for r in rows if "__total__" in r["cite"])
        assert "2 deals" in total["detail"]

    @pytest.mark.asyncio
    async def test_an_owner_can_be_named(self, tools, book, seeded_world):
        who = seeded_world.user_exec_a
        rows = await tools._tool_find_records(
            {
                "entity": "opportunities",
                "filters": {"owner_user_id": f"{who.first_name} {who.last_name}"},
            }
        )
        assert [r for r in rows if not r.get("non_evidence")]

    @pytest.mark.asyncio
    async def test_me_is_not_mistaken_for_a_name(self, session, seeded_world, actor_for, book):
        # "me" must reach the coercer, which knows who is asking. Sending it to
        # the name matcher would look up a user called "me" and refuse.
        exec_tools = AgentReadTools(session, actor_for(seeded_world.user_exec_a))
        rows = await exec_tools._tool_find_records(
            {"entity": "opportunities", "filters": {"owner_user_id": "me"}}
        )
        assert [r for r in rows if not r.get("non_evidence")]

    @pytest.mark.asyncio
    async def test_naming_cannot_reach_another_org(
        self, session, seeded_world, actor_for, book, offering_a, user_exec_b
    ):
        # The candidate lists are scoped. A stranger naming this org's offering
        # must not resolve it, let alone read its deals.
        stranger = AgentReadTools(session, actor_for(user_exec_b))
        with pytest.raises(Validation):
            await stranger._tool_find_records(
                {
                    "entity": "opportunities",
                    "filters": {"service_offering_id": offering_a.name},
                }
            )


class TestAccountsAndContactsAreInScope:
    """"List our accounts" came back as an OUT-OF-SCOPE refusal.

    Nothing was broken: accounts simply were not an entity, so a perfectly
    ordinary question hit the same message as "show me another company's
    deals". A capability gap that presents as a boundary refusal is worse than
    one that presents as an error - it teaches the user not to ask again.
    """

    @pytest.mark.asyncio
    async def test_accounts_can_be_listed(self, tools, book, seeded_world):
        rows = await tools._tool_find_records({"entity": "accounts"})
        real = [r for r in rows if not r.get("non_evidence")]
        assert real, "accounts must be listable"
        names = {r["label"] for r in real}
        assert seeded_world.account_a1.name in names
        assert all(r["cite"].startswith("account:") for r in real)

    @pytest.mark.asyncio
    async def test_an_account_row_cites_the_account_it_names(
        self, tools, book, seeded_world
    ):
        rows = await tools._tool_find_records({"entity": "accounts"})
        row = next(r for r in rows if r.get("label") == seeded_world.account_a1.name)
        assert row["cite"] == f"account:{seeded_world.account_a1.id}"

    @pytest.mark.asyncio
    async def test_accounts_can_be_filtered(self, tools, book, seeded_world):
        rows = await tools._tool_find_records(
            {"entity": "accounts", "filters": {"q": seeded_world.account_a1.name}}
        )
        real = [r for r in rows if not r.get("non_evidence")]
        assert len(real) == 1

    @pytest.mark.asyncio
    async def test_contacts_can_be_listed(self, session, seeded_world, actor_for, tools):
        from src.models.contact import Contact

        c = Contact(
            org_id=seeded_world.org_a.id,
            account_id=seeded_world.account_a1.id,
            first_name="Ada", last_name="Lovelace",
            email=f"ada-{uuid.uuid4().hex[:6]}@example.com",
            owner_user_id=seeded_world.user_rep_a1.id,
        )
        session.add(c)
        await session.flush()
        rows = await tools._tool_find_records({"entity": "contacts"})
        real = [r for r in rows if not r.get("non_evidence")]
        assert any(r["label"] == "Ada Lovelace" for r in real)
        assert any(r["cite"] == f"contact:{c.id}" for r in real)

    @pytest.mark.asyncio
    async def test_a_contact_row_reads_as_a_person_not_a_dict(
        self, session, seeded_world, actor_for, tools
    ):
        # ContactService.list returns composed dicts rather than ORM rows -
        # the one entity whose shape differs, and the one most likely to
        # render as "[object Object]" if that is not handled.
        from src.models.contact import Contact

        c = Contact(
            org_id=seeded_world.org_a.id,
            account_id=seeded_world.account_a1.id,
            first_name="Grace", last_name="Hopper", title="CTO",
            email=f"grace-{uuid.uuid4().hex[:6]}@example.com",
            owner_user_id=seeded_world.user_rep_a1.id,
        )
        session.add(c)
        await session.flush()
        rows = await tools._tool_find_records({"entity": "contacts"})
        row = next(r for r in rows if r.get("label") == "Grace Hopper")
        assert "CTO" in row["detail"]
        assert seeded_world.account_a1.name in row["detail"]

    @pytest.mark.asyncio
    async def test_grouping_accounts_is_refused_in_terms_that_help(
        self, tools, book
    ):
        # Not yet groupable. The refusal has to name what DOES work, or it
        # reads as "there is no such data".
        with pytest.raises(Validation) as err:
            await tools._tool_summarize_records({"entity": "accounts"})
        message = str(err.value)
        assert "find_records" in message
        assert "opportunities or leads" in message

    @pytest.mark.asyncio
    async def test_accounts_stay_inside_the_tenant(
        self, session, seeded_world, actor_for, user_exec_b
    ):
        stranger = AgentReadTools(session, actor_for(user_exec_b))
        rows = await stranger._tool_find_records({"entity": "accounts"})
        blob = repr(rows)
        assert str(seeded_world.account_a1.id) not in blob
        assert str(seeded_world.account_a2.id) not in blob


class TestEveryToolIsScopeChecked:
    """Adding a tool adds ZERO isolation coverage. This makes it cost something.

    None of the repo's scope suites touch `AgentReadTools`, and the only StaffMind
    scope guards are hard-coded lists of tool names. So this parametrizes over
    the LIVE registry: a tool with no entry in the map below fails, which means
    a new tool cannot ship until someone has said how it is scope-tested.
    """

    #: tool name → args to call it with, or None for "takes no scoped read".
    #: Keep the reason in the value, not in a comment somewhere else.
    SCOPED_CALLS: ClassVar[dict[str, dict | None]] = {
        "find_records": {"entity": "opportunities"},
        "summarize_records": {"entity": "opportunities", "group_by": "account"},
        "opportunity_lookup": {"name": "Cmp-"},
        "leads_query": {"question": "how many leads"},
        "deal_assessment": {},
        "opportunity_memory": {},
        "meeting_recap": {},
        "my_focus": {},
        "what_changed": {"hours": 24},
        # Leadership surfaces: a rep gets a refusal row, never data. Covered by
        # test_ask_staffmind_live's leadership gate; here they only have to not
        # leak, which an empty/refusal row satisfies.
        "revenue_review": {},
        "revenue_briefing": {},
        "revenue_memory": {},
        "customer_workspace": {},
        "customer_briefing": {},
        "operations_review": {},
    }

    def test_the_map_covers_every_registered_tool(self):
        from src.agents.tools import registered_tool_names

        registered = set(registered_tool_names())
        missing = registered - set(self.SCOPED_CALLS)
        assert not missing, (
            f"new tools with no scope case: {sorted(missing)}. Add them to "
            "SCOPED_CALLS — a query tool is the likeliest place a tenant leak "
            "appears, and nothing else here covers one."
        )
        stale = set(self.SCOPED_CALLS) - registered
        assert not stale, f"these tools no longer exist: {sorted(stale)}"

    @pytest.mark.asyncio
    @pytest.mark.parametrize("tool_name", sorted(SCOPED_CALLS))
    async def test_no_tool_returns_another_regions_records(
        self, session, seeded_world, actor_for, book, tool_name
    ):
        from src.agents.tools import dispatch_staffmind_tool
        from src.services.ask_staffmind_service import AskStaffMindService

        # pre_sales in region A2 — the role still region-scoped after the
        # 2026-08-12 amendment, so it is the only actor that can demonstrate
        # the region layer at all.
        outsider = actor_for(seeded_world.user_pre_sales_a2)
        svc = AskStaffMindService(session, outsider)
        s = await svc.create_session()
        forbidden = {
            str(o.id) for o in book if o.region_id == seeded_world.region_a1.id
        }
        assert forbidden, "fixture must seed deals the outsider may not see"

        try:
            rows = await dispatch_staffmind_tool(
                AgentReadTools(session, outsider), s, tool_name,
                self.SCOPED_CALLS[tool_name] or {},
            )
        except Validation:
            return  # an honest refusal leaks nothing
        blob = repr(rows)
        for hidden in forbidden:
            assert hidden not in blob, (
                f"{tool_name} returned a record from another region to a "
                f"region-scoped reader: {hidden}"
            )

    @pytest.mark.asyncio
    @pytest.mark.parametrize("tool_name", sorted(SCOPED_CALLS))
    async def test_no_tool_crosses_the_tenant_boundary(
        self, session, seeded_world, actor_for, book, user_exec_b, tool_name
    ):
        from src.agents.tools import dispatch_staffmind_tool
        from src.services.ask_staffmind_service import AskStaffMindService

        stranger = actor_for(user_exec_b)
        svc = AskStaffMindService(session, stranger)
        s = await svc.create_session()
        try:
            rows = await dispatch_staffmind_tool(
                AgentReadTools(session, stranger), s, tool_name,
                self.SCOPED_CALLS[tool_name] or {},
            )
        except Validation:
            return
        blob = repr(rows)
        for hidden in {str(o.id) for o in book}:
            assert hidden not in blob, (
                f"{tool_name} returned another ORG's record: {hidden}"
            )
