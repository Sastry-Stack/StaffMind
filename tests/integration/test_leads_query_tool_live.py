"""Live-Postgres integration tests — the `leads_query` StaffMind/Analyst read tool.

Scope honesty (2026-07-26 review remediation): the tool's catalog entry
promises per-asker scoping, so a rep must get THEIR OWN funnel ("your
leads") — never the whole region's numbers labeled as personal. Leadership
(LEADERSHIP_ROLES + sales_manager) legitimately reads the full visible book
and the header says so ("team scope"). The peer rep lives in the SAME region
as the asker: region scoping alone cannot pass these tests — only a real
owner filter can.
"""

from __future__ import annotations

import uuid

import pytest

from src.models.lead import Lead, LeadStatus
from src.services.agent_read_tools import AgentReadTools

pytestmark = pytest.mark.integration


def _lead(w, owner_id, status: LeadStatus = LeadStatus.NEW) -> Lead:
    return Lead(
        org_id=w.org_a.id,
        region_id=w.region_a1.id,
        owner_user_id=owner_id,
        subject=f"L-{uuid.uuid4().hex[:6]}",
        source_channel="web",
        status=status,
    )


@pytest.fixture
async def rep_peer_a1(session, seeded_world):
    """A second sales_rep in the SAME region as rep_a1 — the case that proves
    owner-scoping (rep_a2 sits in another region, so region scope would
    already hide them and prove nothing)."""
    from src.models.user import User, UserRole

    w = seeded_world
    peer = User(
        org_id=w.org_a.id,
        email=f"peer-a1-{uuid.uuid4().hex[:6]}@example.com",
        first_name="Peer",
        last_name="A1",
        role=UserRole.SALES_REP,
        region_id=w.region_a1.id,
    )
    session.add(peer)
    await session.flush()
    return peer


@pytest.mark.asyncio
async def test_rep_gets_only_their_own_leads_labeled_honestly(
    session, seeded_world, actor_for, rep_peer_a1
):
    w = seeded_world
    session.add_all(
        [
            _lead(w, w.user_rep_a1.id),
            _lead(w, w.user_rep_a1.id, LeadStatus.QUALIFIED),
            _lead(w, rep_peer_a1.id),
            _lead(w, rep_peer_a1.id),
            _lead(w, rep_peer_a1.id),
        ]
    )
    await session.flush()

    rows = await AgentReadTools(
        session, actor_for(w.user_rep_a1)
    )._tool_leads_query("how many leads do I have")

    summary = rows[0]["detail"]
    assert "Total leads: 2" in summary  # the rep's own — not the peer's 3
    assert "your leads" in summary  # honest personal label
    assert "your scope" not in summary  # the old org-wide-mislabeled header
    # The citable per-lead evidence rows are self-scoped too.
    lead_cites = [r for r in rows[1:] if r["cite"].startswith("lead:")]
    assert len(lead_cites) == 2


@pytest.mark.asyncio
async def test_leadership_gets_team_wide_funnel_labeled_team_scope(
    session, seeded_world, actor_for, rep_peer_a1
):
    w = seeded_world
    session.add_all(
        [
            _lead(w, w.user_rep_a1.id),
            _lead(w, rep_peer_a1.id),
            _lead(w, rep_peer_a1.id),
        ]
    )
    await session.flush()

    rows = await AgentReadTools(
        session, actor_for(w.user_exec_a)
    )._tool_leads_query("how is the lead funnel")

    summary = rows[0]["detail"]
    assert "Total leads: 3" in summary  # every owner's leads, one team view
    assert "team scope" in summary  # labeled as the team view it is
