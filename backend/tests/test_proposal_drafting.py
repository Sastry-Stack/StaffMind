
from __future__ import annotations

import pytest

from src.agents import skill_proposal as skill


class _Resp:

    def __init__(self, content: str) -> None:
        self.content = content
        self.confidence = 0.9
        self.rationale = None
        self.provider = "test"
        self.cost_usd = 0.0
        self.model = "test-model"


class _Client:

    def __init__(self, content: str) -> None:
        self._content = content
        self.calls: list[dict] = []

    async def complete(self, *, system, messages, max_tokens, temperature):
        self.calls.append({"system": system, "user": messages[0].content})
        return _Resp(self._content)


CTX = {
    "opportunity_name": "Cloud Migration",
    "account_name": "SooperVision",
    "contact_name": "Dana Reed",
    "service_offering": "Cloud Services",
    "engagement_type": "fixed_bid",
    "amount": "125000",
    "currency": "USD",
    "validity_until": "2026-09-30",
}


class TestTheTwoPromptsAreDifferentJobs:

    def test_the_prompts_are_not_the_same_text(self):
        assert skill._DOCUMENT_SYSTEM != skill._EMAIL_SYSTEM

    def test_they_carry_separate_versions(self):
        assert skill.DOCUMENT_PROMPT_VERSION != skill.EMAIL_PROMPT_VERSION

    def test_the_email_prompt_forbids_restating_the_document(self):
        assert "NOT the proposal" in skill._EMAIL_SYSTEM
        assert "Do not restate" in skill._EMAIL_SYSTEM

    def test_the_email_subject_must_name_the_customer(self):
        assert "SUBJECT" in skill._EMAIL_SYSTEM
        assert "never a bare value" in skill._EMAIL_SYSTEM

    def test_both_forbid_inventing_figures(self):
        for prompt in (skill._DOCUMENT_SYSTEM, skill._EMAIL_SYSTEM):
            assert "NEVER invent" in prompt


class TestDocumentSections:
    @pytest.mark.asyncio
    async def test_returns_the_standard_sections(self):
        client = _Client(
            '{"executive_summary": "A.", "scope_approach": "B.", '
            '"commercials": "C.", "validity_next_steps": "D."}'
        )
        sections, _ = await skill.draft_document_sections(client, context=CTX)
        assert sections == {
            "executive_summary": "A.",
            "scope_approach": "B.",
            "commercials": "C.",
            "validity_next_steps": "D.",
        }

    @pytest.mark.asyncio
    async def test_an_empty_section_is_dropped_not_rendered_blank(self):
        client = _Client(
            '{"executive_summary": "A.", "scope_approach": "   ", '
            '"commercials": "", "validity_next_steps": "D."}'
        )
        sections, _ = await skill.draft_document_sections(client, context=CTX)
        assert set(sections) == {"executive_summary", "validity_next_steps"}

    @pytest.mark.asyncio
    async def test_nothing_usable_returns_none_so_the_caller_falls_back(self):
        client = _Client('{"executive_summary": "", "scope_approach": ""}')
        sections, _ = await skill.draft_document_sections(client, context=CTX)
        assert sections is None

    @pytest.mark.asyncio
    async def test_an_unknown_key_from_the_model_is_ignored(self):
        client = _Client('{"executive_summary": "A.", "bonus_section": "X."}')
        sections, _ = await skill.draft_document_sections(client, context=CTX)
        assert set(sections) == {"executive_summary"}


class TestCoveringEmail:
    @pytest.mark.asyncio
    async def test_returns_subject_and_body(self):
        client = _Client('{"subject": "S", "body_markdown": "B"}')
        email, _ = await skill.draft_covering_email(client, context=CTX)
        assert email == {"subject": "S", "body_markdown": "B"}

    @pytest.mark.asyncio
    async def test_a_half_draft_is_no_draft(self):
        for payload in ('{"subject": "S"}', '{"body_markdown": "B"}', "{}"):
            email, _ = await skill.draft_covering_email(_Client(payload), context=CTX)
            assert email is None, payload

    @pytest.mark.asyncio
    async def test_the_sender_name_reaches_the_prompt(self):
        client = _Client('{"subject": "S", "body_markdown": "B"}')
        await skill.draft_covering_email(client, context=CTX, sender_name="Dev Rep")
        assert "Dev Rep" in client.calls[0]["user"]


class TestGroundingContext:

    @pytest.mark.asyncio
    async def test_every_deal_fact_reaches_the_model(self):
        client = _Client('{"executive_summary": "A."}')
        await skill.draft_document_sections(client, context=CTX)
        sent = client.calls[0]["user"]
        for value in (
            "SooperVision", "Dana Reed", "Cloud Services",
            "fixed_bid", "125000", "USD", "2026-09-30",
        ):
            assert value in sent, value


class TestFallbacks:

    def test_document_fallback_names_the_deal_and_value(self):
        sections = skill.fallback_document_sections(CTX)
        joined = " ".join(sections.values())
        assert "Cloud Migration" in joined
        assert "USD 125,000" in joined

    def test_email_fallback_greets_by_first_name_and_signs_off(self):
        email = skill.fallback_covering_email(CTX, sender_name="Dev Rep")
        assert email["body_markdown"].startswith("Hi Dana,")
        assert email["body_markdown"].rstrip().endswith("Dev Rep")

    def test_email_fallback_subject_names_the_customer(self):
        email = skill.fallback_covering_email(CTX)
        assert "SooperVision" in email["subject"]
        assert "Cloud Migration" in email["subject"]

    def test_no_placeholder_signature_when_the_sender_is_unknown(self):
        body = skill.fallback_covering_email(CTX)["body_markdown"]
        assert "[Your Name]" not in body
        assert body.rstrip().endswith("Best regards,")

    def test_a_bare_context_still_produces_something_sendable(self):
        sections = skill.fallback_document_sections({})
        email = skill.fallback_covering_email({})
        assert all(v.strip() for v in sections.values())
        assert email["subject"].strip() and email["body_markdown"].strip()

    def test_the_two_fallbacks_are_not_the_same_text(self):
        doc = " ".join(skill.fallback_document_sections(CTX).values())
        mail = skill.fallback_covering_email(CTX)["body_markdown"]
        assert doc.strip() != mail.strip()
