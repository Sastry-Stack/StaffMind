"""Proposal drafting — the pure half.

A proposal is TWO artefacts: the document the customer circulates, and the
covering email that carries it. Until 2026-08-30 it was one piece of text used
twice (`body = quote.narrative or subject`), so there was nothing to review
separately and no way to correct one without the other.

These pin the parts that need no database: the prompts, the fallbacks, and the
shape of what the model is asked to produce.
"""

from __future__ import annotations

import pytest

from src.agents import skill_proposal as skill


class _Resp:
    """Minimal stand-in for an LLMResponse."""

    def __init__(self, content: str) -> None:
        self.content = content
        self.confidence = 0.9
        self.rationale = None
        self.provider = "test"
        self.cost_usd = 0.0
        self.model = "test-model"


class _Client:
    """Returns a canned completion; records what it was asked."""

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
    """The defect was ONE text serving both purposes. If the prompts ever
    converge, the feature has quietly regressed to what it replaced."""

    def test_the_prompts_are_not_the_same_text(self):
        assert skill._DOCUMENT_SYSTEM != skill._EMAIL_SYSTEM

    def test_they_carry_separate_versions(self):
        assert skill.DOCUMENT_PROMPT_VERSION != skill.EMAIL_PROMPT_VERSION

    def test_the_email_prompt_forbids_restating_the_document(self):
        """A covering email that repeats the proposal is the old behaviour in a
        new shape."""
        assert "NOT the proposal" in skill._EMAIL_SYSTEM
        assert "Do not restate" in skill._EMAIL_SYSTEM

    def test_the_email_subject_must_name_the_customer(self):
        """The old subject was `Proposal — USD 250,000`: no customer, no deal,
        unfindable in an inbox."""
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
        """A heading with nothing under it reads as a mistake, and padding it
        would be fabrication — so the section simply does not exist."""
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
        """The renderer walks DOCUMENT_SECTIONS, so an invented key would be
        silently dropped there anyway — dropping it here keeps the stored value
        honest about what the document contains."""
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
        """Subject with no body (or the reverse) is not a usable email; the
        caller must fall back rather than send half of one."""
        for payload in ('{"subject": "S"}', '{"body_markdown": "B"}', "{}"):
            email, _ = await skill.draft_covering_email(_Client(payload), context=CTX)
            assert email is None, payload

    @pytest.mark.asyncio
    async def test_the_sender_name_reaches_the_prompt(self):
        """So the sign-off is a real person and never "[Your Name]"."""
        client = _Client('{"subject": "S", "body_markdown": "B"}')
        await skill.draft_covering_email(client, context=CTX, sender_name="Dev Rep")
        assert "Dev Rep" in client.calls[0]["user"]


class TestGroundingContext:
    """The model used to receive `{deal name, amount, currency}` and nothing
    else — which is why drafts read generically."""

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
    """Reached when the provider is unavailable. They must state only what the
    record holds — a fallback that guessed would be worse than a plain one."""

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
        """A customer must never receive "[Your Name]"."""
        body = skill.fallback_covering_email(CTX)["body_markdown"]
        assert "[Your Name]" not in body
        assert body.rstrip().endswith("Best regards,")

    def test_a_bare_context_still_produces_something_sendable(self):
        """Absent facts are dropped from the context, so the fallbacks have to
        cope with almost nothing."""
        sections = skill.fallback_document_sections({})
        email = skill.fallback_covering_email({})
        assert all(v.strip() for v in sections.values())
        assert email["subject"].strip() and email["body_markdown"].strip()

    def test_the_two_fallbacks_are_not_the_same_text(self):
        """The whole defect, in its simplest form."""
        doc = " ".join(skill.fallback_document_sections(CTX).values())
        mail = skill.fallback_covering_email(CTX)["body_markdown"]
        assert doc.strip() != mail.strip()
