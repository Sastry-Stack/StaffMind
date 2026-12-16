"""Live-Postgres tests — finding a customer by an imperfectly typed name.

Reported from the running app: asking about "Western Governor University"
returned *no such account*, while "Western Governors University" sat in the
book. The missing letter is MID-string, so the plain `ilike('%name%')` the
agent used could not match it — a substring test only forgives characters
dropped from the ENDS.

The platform already had the right instrument. `AccountService.dedup_check`
does trigram similarity, honours the org's threshold and carries all three
Iron-Rule-4 layers; the agent simply had a second, weaker implementation of
"find an account by name" (rule 12). It now uses the good one.

The other half matters just as much: a near match is USED, never quietly
swapped in. An answer about a different customer from the one that was named
must never be indistinguishable from an answer about the one that was.
"""

from __future__ import annotations

import uuid

import pytest

from src.services.agent_read_tools import AgentReadTools

pytestmark = pytest.mark.integration


@pytest.fixture
async def named_accounts(session, seeded_world):
    """Two accounts whose names collide the way real ones do."""
    from src.models.account import Account

    made = {}
    for key, name in (
        # The reported case, reproduced: an 's' in the middle.
        ("governors", "Western Governors University"),
        # A pair close to EACH OTHER, to prove we ask rather than guess.
        ("health_a", "Northwind Health"),
        ("health_b", "Northwind Health Group"),
    ):
        acct = Account(
            org_id=seeded_world.org_a.id,
            name=name,
            normalized_name=name.lower().replace(" ", ""),
            region_id=seeded_world.region_a1.id,
            owner_user_id=seeded_world.user_rep_a1.id,
        )
        session.add(acct)
        made[key] = acct
    await session.flush()
    return made


@pytest.fixture
def tools(session, seeded_world, actor_for):
    return AgentReadTools(session, actor_for(seeded_world.user_exec_a))


class TestTheReportedCase:
    @pytest.mark.asyncio
    async def test_a_letter_missing_mid_name_still_finds_the_account(
        self, tools, named_accounts
    ):
        found, substituted, ambiguous = await tools._resolve_account_by_name(
            "Western Governor University"
        )
        assert found == str(named_accounts["governors"].id)
        assert substituted == "Western Governors University"
        assert ambiguous == []

    @pytest.mark.asyncio
    async def test_the_exact_name_reports_no_substitution(
        self, tools, named_accounts
    ):
        found, substituted, _ = await tools._resolve_account_by_name(
            "Western Governors University"
        )
        assert found == str(named_accounts["governors"].id)
        # Nothing was swapped, so there is nothing to declare — a caveat on an
        # exact match would train the reader to ignore caveats.
        assert substituted is None

    @pytest.mark.asyncio
    async def test_the_substitution_is_declared_in_the_evidence(
        self, tools, named_accounts
    ):
        rows = await tools._tool_customer_workspace(
            {"name": "Western Governor University"}
        )
        note = next(
            (r for r in rows if r.get("cite") == "customer_workspace:name_match"),
            None,
        )
        assert note is not None, "a swapped name must never be silent"
        assert "Western Governors University" in note["detail"]
        assert "Western Governor University" in note["detail"]
        # Non-citable: the model must be able to say it, never cite it as a fact.
        assert note["non_evidence"] is True
        # ...and it leads, so the model meets the caveat before the figures.
        assert rows[0] is note

    @pytest.mark.asyncio
    async def test_an_exact_match_carries_no_such_note(self, tools, named_accounts):
        rows = await tools._tool_customer_workspace(
            {"name": "Western Governors University"}
        )
        assert all(
            r.get("cite") != "customer_workspace:name_match" for r in rows
        )


class TestItAsksRatherThanGuesses:
    @pytest.mark.asyncio
    async def test_two_equally_close_names_produce_a_question(
        self, tools, named_accounts
    ):
        found, substituted, ambiguous = await tools._resolve_account_by_name(
            "Northwind Healthcare"
        )
        # Picking either would be a coin toss wearing a citation.
        assert found is None and substituted is None
        assert len(ambiguous) >= 2

    @pytest.mark.asyncio
    async def test_the_question_names_the_candidates(self, tools, named_accounts):
        rows = await tools._tool_customer_workspace({"name": "Northwind Healthcare"})
        assert len(rows) == 1
        row = rows[0]
        assert row["cite"] == "customer_workspace:ambiguous"
        assert "Northwind Health" in row["detail"]
        assert row["non_evidence"] is True

    @pytest.mark.asyncio
    async def test_a_name_resembling_nothing_is_still_not_found(
        self, tools, named_accounts
    ):
        found, substituted, ambiguous = await tools._resolve_account_by_name(
            "Zzyzx Holdings"
        )
        assert (found, substituted, ambiguous) == (None, None, [])

    @pytest.mark.asyncio
    async def test_an_empty_name_asks_for_one(self, tools):
        assert await tools._resolve_account_by_name("   ") == (None, None, [])


class TestScopeStillHolds:
    @pytest.mark.asyncio
    async def test_fuzzy_matching_cannot_reach_another_region(
        self, session, seeded_world, actor_for, named_accounts
    ):
        # The near-match path runs through dedup_check, which carries all three
        # Iron-Rule-4 layers — but a fuzzy search is exactly where a scope leak
        # would hide, so it is asserted rather than assumed.
        outsider = AgentReadTools(
            session, actor_for(seeded_world.user_pre_sales_a2)
        )
        found, substituted, ambiguous = await outsider._resolve_account_by_name(
            "Western Governor University"
        )
        assert (found, substituted, ambiguous) == (None, None, [])

    @pytest.mark.asyncio
    async def test_fuzzy_matching_cannot_cross_orgs(
        self, session, seeded_world, named_accounts
    ):
        from src.services.base import ActorContext

        stranger = AgentReadTools(
            session,
            ActorContext(
                org_id=seeded_world.org_b.id,
                user_id=uuid.uuid4(),
                role="exec",
                region_id=seeded_world.region_b1.id,
                is_restricted_partner=False,
            ),
        )
        assert await stranger._resolve_account_by_name(
            "Western Governor University"
        ) == (None, None, [])
