"""A research run that produced no answer is a FAILED run, not an empty one.

Reported live: a long enrichment came back showing a green "Live web search ·
sources cited below" badge over "No industry suggested / No revenue band
suggested", an empty intelligence section, and an enabled "Accept & apply".

Cause: `extract_json_object` returns `{}` when it cannot recover an object from
the response, and that was handed back as a successful result. So a run whose
answer never arrived became a persisted AgentDecision claiming the agent had
looked and found nothing — a claim with nothing behind it (rule 3), and one a
user could Accept.

Why it tracked with SLOW runs, which is what made it look like a timeout:
`max_tokens` pays for the tool calls, the tool RESULTS and the final answer out
of one budget, so the runs that search hardest are exactly the ones that run out
before they can reply. `stop_reason == "max_tokens"` is the adapter's own signal
for that (it already maps it to a low confidence) and the agent never read it.

The distinction these pin, and the reason "no result" cannot simply be treated
as failure: an account with no web presence legitimately enriches to nothing.
"the model answered, and the answer is empty" must stay a valid outcome;
"the model never answered" must not.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from src.agents import agt_01_enrichment as agt01
from src.core.exceptions import DegradedMode


class _FakeLLM:
    """Returns one canned response, recording the max_tokens it was asked for."""

    def __init__(self, content: str, stop_reason: str = "end_turn"):
        self._content = content
        self._stop = stop_reason
        self.max_tokens_seen: int | None = None

    async def complete(self, **kw):
        self.max_tokens_seen = kw.get("max_tokens")
        return SimpleNamespace(
            content=self._content,
            confidence=0.5,
            rationale="test",
            model="test",
            provider="test",
            input_tokens=10,
            output_tokens=20,
            stop_reason=self._stop,
        )


ACCOUNT = SimpleNamespace(
    id="11111111-1111-1111-1111-111111111111",
    name="Clinovo",
    domain="clinovo.com",
    country="US",
    industry_type_id=None,
    revenue_band=None,
    employee_count=None,
)


@pytest.fixture(autouse=True)
def _stub_account_read(monkeypatch):
    """`_run` is the real seam (call → parse → _meta stamp), and it starts with
    an Iron-Rule-4 scoped account read. Stub only that read, so the code under
    test is the actual production method rather than a copy of it."""
    class _Svc:
        def __init__(self, *_a, **_kw):
            pass

        async def get(self, _account_id):
            return ACCOUNT

    monkeypatch.setattr(agt01, "AccountService", _Svc)

    async def _industry_name(_session, _id):
        return None

    import src.services.industry_type_resolver as itr
    monkeypatch.setattr(itr, "industry_name", _industry_name)


def _agent(llm: _FakeLLM) -> agt01.EnrichmentAgent:
    a = object.__new__(agt01.EnrichmentAgent)
    a._llm = llm          # type: ignore[attr-defined]
    a.session = None      # type: ignore[attr-defined]
    a.actor = None        # type: ignore[attr-defined]
    return a


async def _research(agent):
    """Drive the real production method."""
    return await agent._run(account_id=ACCOUNT.id, linked_entity_type="accounts")


# ── the reported failure ───────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_an_unparseable_response_fails_instead_of_returning_nothing():
    """The screenshot case. Prose with no JSON object in it parses to {} —
    which used to become a 'successful' empty enrichment."""
    agent = _agent(_FakeLLM("I searched several sources but could not conclude"))
    with pytest.raises(DegradedMode) as err:
        await _research(agent)
    assert "usable answer" in str(err.value).lower()


@pytest.mark.asyncio
async def test_a_truncated_search_says_it_ran_out_of_room():
    """The slow-run case: the budget went on search results and the answer was
    cut off. The user needs to know to retry, not to see a blank result."""
    agent = _agent(_FakeLLM('{"industry": "Bio', stop_reason="max_tokens"))
    with pytest.raises(DegradedMode) as err:
        await _research(agent)
    assert "budget" in str(err.value).lower()


@pytest.mark.asyncio
async def test_truncated_with_only_preamble_keys_is_a_failure():
    """The shape that distinguishes "cut off" from "unparseable": the model got
    as far as emitting some bookkeeping keys, then ran out of budget before any
    finding. It PARSES to a non-empty object, so a guard that only checks for an
    empty parse waves it through and the user sees the blank dialog again.
    Nothing here is a result — reporting no findings would be reporting a
    failure as an answer."""
    agent = _agent(_FakeLLM(
        '{"confidence_self_assessment": "medium", "notes": "searching"}',
        stop_reason="max_tokens",
    ))
    with pytest.raises(DegradedMode):
        await _research(agent)


@pytest.mark.asyncio
async def test_an_empty_object_is_still_a_failure():
    """A bare {} means the model emitted no fields at all. There is nothing to
    show and nothing to accept."""
    agent = _agent(_FakeLLM("{}"))
    with pytest.raises(DegradedMode):
        await _research(agent)


# ── what must still be allowed ─────────────────────────────────────────────


@pytest.mark.asyncio
async def test_an_honest_empty_answer_is_NOT_a_failure():
    """A small private company with no web presence enriches to nothing, and
    that is a real result: the model answered, the answer is 'I found nothing'.
    Treating this as failure would hide a legitimate outcome behind a retry
    loop that can never succeed."""
    agent = _agent(_FakeLLM(
        '{"industry": null, "revenue_band": null, "employee_count": null,'
        ' "decision_makers": [], "recent_news": [], "sources": []}'
    ))
    _resp, out = await _research(agent)
    assert out["_meta"]["web_search_used"] is True
    assert out["industry"] is None


@pytest.mark.asyncio
async def test_a_truncated_response_that_still_carries_findings_is_kept():
    """Truncation alone is not fatal. If the answer was cut off AFTER real
    fields landed, discarding them would throw away research we paid for —
    the same mistake as refusing a whole payload for one bad field."""
    agent = _agent(_FakeLLM(
        '{"industry": "Biotechnology", "employee_count": 400}',
        stop_reason="max_tokens",
    ))
    _resp, out = await _research(agent)
    assert out["industry"] == "Biotechnology"
    assert out["employee_count"] == 400


@pytest.mark.asyncio
async def test_a_normal_run_is_untouched():
    agent = _agent(_FakeLLM(
        '{"industry": "Healthcare", "revenue_band": "under_50m",'
        ' "sources": ["https://example.com"]}'
    ))
    _resp, out = await _research(agent)
    assert out["industry"] == "Healthcare"
    assert out["_meta"]["account_id"] == str(ACCOUNT.id)


@pytest.mark.asyncio
async def test_the_search_path_has_room_to_answer_after_searching():
    """The budget pays for tool calls, tool RESULTS and the reply. At 2500 the
    thorough runs were being cut off mid-answer, which is what made 'slow'
    look like 'empty'."""
    llm = _FakeLLM('{"industry": "Healthcare"}')
    await _research(_agent(llm))
    assert llm.max_tokens_seen is not None
    assert llm.max_tokens_seen >= 4000
