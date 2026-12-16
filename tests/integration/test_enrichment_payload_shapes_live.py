"""Approving enrichment must not 422 because the model phrased a field oddly.

Reported live: "sometimes getting 422 Request Failed while approving AI
Decisions, potentially related to Account enrichment."

`validate_payload` raises Validation, which maps to HTTP 422, so anything the
`apply_enrichment` contract refuses reaches the user as a bare "422 Request
Failed" on Accept — and the WHOLE run is discarded with it: the headcount, the
decision-makers, the headlines and the sources that were all perfectly valid.

Cause: every field was coerced on the way into that payload EXCEPT `industry`
and `revenue_band`, which were passed through raw into `str | None`
(max_length=2000). A live model does not reliably return a bare short string —
it hedges with a list, answers revenue with a number, or writes a sentence.
Coerced neighbours absorbed 30 decision-makers and 60 sources without
complaint; these two refused the entire payload.

The payload model's own comment already stated the principle, after the same
class of bug on 2026-08-19 ("a 140-char industry lost an entire researched
run"): *a field the agent got wrong must cost that field, never the run.* The
bound was raised 100 → 2000 then; the TYPE was never fixed, so the bug survived
in a new shape.

These pin the principle rather than the specific shapes — the point is not that
a list works, it is that ONE malformed field can never take the run with it.
Coercion here makes the payload well-FORMED only; whether a value is USABLE
stays with the handler (`is_unusable_enrichment_value`, the industry-catalog
resolve, the revenue-band enum), which is why some of these end with no
industry on the account and that is correct.
"""

from __future__ import annotations

import pytest

from src.models.action_intent import ActionIntent, IntentStatus
from src.models.agent_decision import AgentDecision, HitlStatus
from src.services.action_engine import coerce_revenue_band
from src.services.agent_decision_service import (
    AgentDecisionService,
    _as_text,
)

pytestmark = pytest.mark.integration


def _decision(w, account, output: dict) -> AgentDecision:
    return AgentDecision(
        org_id=w.org_a.id,
        agent_id="AGT-01",
        agent_version="v1",
        linked_entity_type="accounts",
        linked_entity_id=account.id,
        triggered_by="test",
        input_summary="enrich account",
        output={**output, "_meta": {"account_id": str(account.id)}},
        confidence=0.5,
        rationale="enrichment run",
        latency_ms=1,
        llm_provider="mock",
        hitl_status=HitlStatus.PENDING,
    )


async def _approve(session, w, actor_for, output: dict):
    d = _decision(w, w.account_a1, output)
    session.add(d)
    await session.flush()
    await AgentDecisionService(session, actor_for(w.user_exec_a)).approve(d.id)
    return d


async def _intent_for(session, w, decision):
    from sqlalchemy import select
    return (
        await session.execute(
            select(ActionIntent).where(ActionIntent.agent_decision_id == decision.id)
        )
    ).scalars().first()


# ── the shapes that used to 422 ─────────────────────────────────────────────


@pytest.mark.asyncio
async def test_a_hedged_industry_list_no_longer_kills_the_run(
    session, seeded_world, actor_for
):
    """The exact reported failure. The model could not choose between two
    sectors, so it returned both — and the headcount, sources and everything
    else went in the bin with the 422."""
    w = seeded_world
    d = await _approve(session, w, actor_for, {
        "industry": ["Manufacturing", "Mining & Metals"],
        "employee_count": 5000,
        "sources": ["https://example.com/a"],
    })
    intent = await _intent_for(session, w, d)
    assert intent is not None, "the run must reach the engine, not 422"
    # The rest of the run SURVIVED — that is the whole point.
    assert intent.payload["employee_count"] == 5000
    assert intent.payload["sources"] == ["https://example.com/a"]
    # First usable option, not an invented merge of the two.
    assert intent.payload["industry"] == "Manufacturing"


@pytest.mark.asyncio
async def test_revenue_band_as_a_number_costs_only_that_field(
    session, seeded_world, actor_for
):
    """Asked for a band, the model answered with revenue. That is a wrong
    VALUE, which the handler is entitled to reject — but it must not refuse
    the payload and take the good fields with it."""
    w = seeded_world
    d = await _approve(session, w, actor_for, {
        "revenue_band": 3_500_000_000,
        "industry": "Manufacturing",
        "employee_count": 1200,
    })
    intent = await _intent_for(session, w, d)
    assert intent is not None
    assert intent.payload["employee_count"] == 1200
    assert intent.payload["industry"] == "Manufacturing"


@pytest.mark.asyncio
async def test_a_long_industry_sentence_costs_only_its_own_tail(
    session, seeded_world, actor_for
):
    """The 2026-08-19 bug in its surviving form: over the 2000-char bound the
    payload was refused outright. Truncation keeps the run alive; the handler
    still rejects prose-not-a-value, so nothing junk lands on the account."""
    w = seeded_world
    d = await _approve(session, w, actor_for, {
        "industry": "x" * 2500,
        "employee_count": 800,
    })
    intent = await _intent_for(session, w, d)
    assert intent is not None
    assert len(intent.payload["industry"]) == 2000
    assert intent.payload["employee_count"] == 800


@pytest.mark.asyncio
async def test_a_structured_industry_object_is_dropped_not_guessed_at(
    session, seeded_world, actor_for
):
    """A dict has no unambiguous single value and guessing at key names would
    be inventing an answer (rule 3). The field is dropped; the run continues."""
    w = seeded_world
    d = await _approve(session, w, actor_for, {
        "industry": {"primary": "Manufacturing", "secondary": "Mining"},
        "employee_count": 640,
    })
    intent = await _intent_for(session, w, d)
    assert intent is not None
    assert intent.payload["industry"] is None
    assert intent.payload["employee_count"] == 640


# ── what must NOT change ───────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_a_well_formed_run_still_applies(session, seeded_world, actor_for):
    """Regression floor: the ordinary case keeps working, industry resolved
    against the catalog exactly as before."""
    from src.services.industry_type_resolver import industry_name

    w = seeded_world
    account = w.account_a1
    d = await _approve(session, w, actor_for, {
        "industry": "Healthcare", "employee_count": 3200,
    })
    intent = await _intent_for(session, w, d)
    assert intent is not None
    assert intent.status in (IntentStatus.EXECUTED, IntentStatus.APPROVED)
    await session.refresh(account)
    assert await industry_name(session, account.industry_type_id) == "Healthcare"


@pytest.mark.asyncio
async def test_a_run_with_nothing_usable_still_applies_nothing(
    session, seeded_world, actor_for
):
    """Coercion must not manufacture content. An output with no usable field
    still reaches the audited 'nothing to apply' branch and submits no intent —
    approving a narrative is a judgement, not an apply."""
    w = seeded_world
    d = await _approve(session, w, actor_for, {
        "industry": None, "revenue_band": {}, "employee_count": "unknown",
    })
    assert await _intent_for(session, w, d) is None


# ── the coercer itself ─────────────────────────────────────────────────────


def test_as_text_never_invents_a_value():
    # A flag is not a value: bool is an int subclass, so this needs its own arm.
    assert _as_text(True) is None
    assert _as_text(False) is None
    assert _as_text(None) is None
    assert _as_text({}) is None
    assert _as_text([]) is None
    assert _as_text('   ') is None            # whitespace is absence
    assert _as_text(['', None, {}]) is None   # nothing usable in the list


def test_as_text_keeps_what_is_there():
    assert _as_text('Manufacturing') == 'Manufacturing'
    assert _as_text('  Manufacturing  ') == 'Manufacturing'
    assert _as_text(['Mining', 'Manufacturing']) == 'Mining'   # first usable
    assert _as_text([None, '', 'Retail']) == 'Retail'
    assert _as_text(1200) == '1200'
    assert len(_as_text('y' * 5000)) == 2000
    # Nested one level deeper than expected still yields the value rather than
    # discarding research we paid for.
    assert _as_text([['Software & SaaS']]) == 'Software & SaaS'


# ── the revenue-band 500 this file uncovered ───────────────────────────────
#
# Found by the number-as-band case above. The handler did
# `RevenueBand(str(...))` directly, under the comment "Fail loudly on a
# genuine-but-invalid band". A bare ValueError is not loud: it is an unhandled
# 500 that rolls the transaction back, so the industry, headcount and
# intelligence from the SAME run are discarded with it.
#
# It did not need an exotic input either — it was reachable before any coercion
# existed, with a plain string that simply is not an enum member: "1B-5B",
# "Large", or the right band in the wrong case. The members are lowercase
# snake_case and a model has no reason to know that.


def test_revenue_band_tolerates_spelling_but_not_invention():
    from src.models.account import RevenueBand

    # Spelling variations resolve — a band typed 'Over 1B' failing was an
    # inconsistency with the case-insensitive industry lookup, not a safeguard.
    assert coerce_revenue_band('over_1b') is RevenueBand.OVER_1B
    assert coerce_revenue_band('Over 1B') is RevenueBand.OVER_1B
    assert coerce_revenue_band('OVER-1B') is RevenueBand.OVER_1B
    assert coerce_revenue_band('OVER_1B') is RevenueBand.OVER_1B      # member name
    assert coerce_revenue_band('under_50m') is RevenueBand.UNDER_50M

    # Bands we do not have are REFUSED, not coerced into a neighbour. Guessing
    # which band "$300M" belongs to would be inventing data (rule 3).
    for junk in ('1B-5B', 'Large', '$300M', '3500000000', '', '   ', None, True, {}):
        assert coerce_revenue_band(junk) is None, junk


@pytest.mark.asyncio
async def test_an_unknown_band_is_refused_out_loud_and_costs_only_itself(
    session, seeded_world, actor_for
):
    """The whole point: no 500, no silent drop, and the rest of the run lands."""
    w = seeded_world
    account = w.account_a1
    before = account.revenue_band
    d = await _approve(session, w, actor_for, {
        "revenue_band": "1B-5B",          # no such band
        "industry": "Healthcare",
        "employee_count": 410,
    })
    intent = await _intent_for(session, w, d)
    assert intent is not None

    await session.refresh(account)
    # Not stored...
    assert account.revenue_band == before
    # ...and not silent: the refusal is named in the executed result, so the
    # audit records that we declined what the agent claimed.
    assert (intent.result or {}).get("ignored", {}).get("revenue_band") == "1B-5B"
    # ...while everything else the run found still applied.
    assert account.employee_count == 410
