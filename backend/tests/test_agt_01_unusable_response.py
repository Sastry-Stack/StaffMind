
from __future__ import annotations

from types import SimpleNamespace

import pytest

from src.agents import agt_01_enrichment as agt01
from src.core.exceptions import DegradedMode


class _FakeLLM:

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
    return await agent._run(account_id=ACCOUNT.id, linked_entity_type="accounts")


@pytest.mark.asyncio
async def test_an_unparseable_response_fails_instead_of_returning_nothing():
    agent = _agent(_FakeLLM("I searched several sources but could not conclude"))
    with pytest.raises(DegradedMode) as err:
        await _research(agent)
    assert "usable answer" in str(err.value).lower()


@pytest.mark.asyncio
async def test_a_truncated_search_says_it_ran_out_of_room():
    agent = _agent(_FakeLLM('{"industry": "Bio', stop_reason="max_tokens"))
    with pytest.raises(DegradedMode) as err:
        await _research(agent)
    assert "budget" in str(err.value).lower()


@pytest.mark.asyncio
async def test_truncated_with_only_preamble_keys_is_a_failure():
    agent = _agent(_FakeLLM(
        '{"confidence_self_assessment": "medium", "notes": "searching"}',
        stop_reason="max_tokens",
    ))
    with pytest.raises(DegradedMode):
        await _research(agent)


@pytest.mark.asyncio
async def test_an_empty_object_is_still_a_failure():
    agent = _agent(_FakeLLM("{}"))
    with pytest.raises(DegradedMode):
        await _research(agent)


@pytest.mark.asyncio
async def test_an_honest_empty_answer_is_NOT_a_failure():
    agent = _agent(_FakeLLM(
        '{"industry": null, "revenue_band": null, "employee_count": null,'
        ' "decision_makers": [], "recent_news": [], "sources": []}'
    ))
    _resp, out = await _research(agent)
    assert out["_meta"]["web_search_used"] is True
    assert out["industry"] is None


@pytest.mark.asyncio
async def test_a_truncated_response_that_still_carries_findings_is_kept():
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
    llm = _FakeLLM('{"industry": "Healthcare"}')
    await _research(_agent(llm))
    assert llm.max_tokens_seen is not None
    assert llm.max_tokens_seen >= 4000
