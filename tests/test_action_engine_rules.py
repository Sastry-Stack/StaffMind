"""Action Execution Engine — pure governance rules (MISSION-002, closes F-01
for the implemented intent set).

Tests the REAL registry/policy functions in src/services/action_engine.
The permanent guarantees:

  * Unknown or malformed intents are rejected at the door (fail closed).
  * Customer-visible intents ALWAYS require approval — no actor kind, no
    pre-approval flag, no code path can bypass the L1 floor (ADR-004).
  * Agent-originated internal work routes to approval unless a human
    decision already authorized it (pre_approved carries the human's id).
  * Idempotency keys are deterministic.
  * Only the subject's owner or a manager+ may execute an approved
    customer-visible send.
"""

from __future__ import annotations

import uuid

import pytest

from src.core.exceptions import Validation
from src.services.action_engine import (
    Route,
    approver_may_execute,
    decide_route,
    derive_idempotency_key,
    intent_spec,
    validate_payload,
)

OWNER = uuid.uuid4()
OTHER = uuid.uuid4()


class TestRegistry:
    def test_known_intents_have_specs(self) -> None:
        for name in ("record_meeting_summary", "create_task", "send_follow_up_email"):
            spec = intent_spec(name)
            assert spec.intent_type == name

    def test_unknown_intent_fails_closed(self) -> None:
        with pytest.raises(Validation, match="Unknown intent"):
            intent_spec("drop_all_tables")

    def test_payload_validation_rejects_garbage(self) -> None:
        with pytest.raises(Validation):
            validate_payload("create_task", {"title": ""})  # missing/blank fields

    def test_payload_validation_normalizes(self) -> None:
        payload = validate_payload(
            "create_task",
            {
                "entity_type": "opportunities",
                "entity_id": str(OWNER),
                "title": "  Send security doc  ",
                "owner_user_id": str(OTHER),
            },
        )
        assert payload["title"] == "Send security doc"

    def test_extra_fields_rejected(self) -> None:
        with pytest.raises(Validation):
            validate_payload(
                "record_meeting_summary",
                {"transcript_id": str(OWNER), "summary": {}, "evil": True},
            )

    # J001 — meeting→deal anchoring intent.
    # MVP-1 Wave A — CS handoff intent (internal, auto).
    def test_create_cs_handoff_has_spec(self) -> None:
        spec = intent_spec("create_cs_handoff")
        assert spec.customer_visible is False
        assert spec.auto_for_internal is True

    # MVP-1 Wave C — proposal send (customer-facing, L1 forever).
    def test_send_proposal_is_customer_visible(self) -> None:
        assert intent_spec("send_proposal").customer_visible is True

    # MVP-1 Wave B — CLM seam intents (internal, auto).
    def test_clm_intents_have_specs(self) -> None:
        for name in ("request_contract", "apply_contract_executed"):
            spec = intent_spec(name)
            assert spec.customer_visible is False
            assert spec.auto_for_internal is True

    def test_apply_contract_executed_payload_requires_contract_id(self) -> None:
        with pytest.raises(Validation):
            validate_payload("apply_contract_executed", {"clm_request_id": "req-1"})

    def test_link_meeting_to_deal_has_spec(self) -> None:
        spec = intent_spec("link_meeting_to_deal")
        assert spec.intent_type == "link_meeting_to_deal"
        # Internal, non-customer-visible act; supersede is the undo
        # (re-anchor overwrites the same Activity row).
        assert spec.customer_visible is False
        assert spec.auto_for_internal is True
        assert spec.undo == "supersede"

    def test_link_meeting_payload_normalizes_and_sorts_contacts(self) -> None:
        c1, c2 = uuid.uuid4(), uuid.uuid4()
        lo, hi = sorted([c1, c2], key=str)
        payload = validate_payload(
            "link_meeting_to_deal",
            {
                "transcript_id": str(OWNER),
                "opportunity_id": str(OTHER),
                "account_id": str(OWNER),
                # Deliberately unsorted — idempotency must not depend on order.
                "contact_ids": [str(hi), str(lo)],
                "primary_contact_id": str(lo),
            },
        )
        assert payload["contact_ids"] == [str(lo), str(hi)]

    def test_link_meeting_payload_requires_core_fields(self) -> None:
        with pytest.raises(Validation):
            validate_payload("link_meeting_to_deal", {"transcript_id": str(OWNER)})


class TestPolicy:
    def test_internal_artifact_is_auto_for_agent(self) -> None:
        assert decide_route("record_meeting_summary", actor_kind="agent") is Route.AUTO

    def test_agent_task_requires_approval(self) -> None:
        assert decide_route("create_task", actor_kind="agent") is Route.APPROVAL

    def test_agent_task_pre_approved_by_human_is_auto(self) -> None:
        """The AGT-06 pattern: a human decision (tag approval) IS the approval."""
        assert (
            decide_route("create_task", actor_kind="agent", pre_approved_by=OWNER)
            is Route.AUTO
        )

    def test_human_task_is_auto(self) -> None:
        assert decide_route("create_task", actor_kind="human") is Route.AUTO

    def test_link_meeting_is_auto_for_agent(self) -> None:
        """Anchoring is an internal, evidence-backed act — the Scribe
        performs it automatically; no human gate (J001)."""
        assert decide_route("link_meeting_to_deal", actor_kind="agent") is Route.AUTO

    def test_create_cs_handoff_is_auto_for_agent(self) -> None:
        assert decide_route("create_cs_handoff", actor_kind="agent") is Route.AUTO

    def test_clm_intents_auto_for_agent(self) -> None:
        for name in ("request_contract", "apply_contract_executed"):
            assert decide_route(name, actor_kind="agent") is Route.AUTO

    @pytest.mark.parametrize("actor_kind", ["agent", "human"])
    def test_send_proposal_always_requires_approval(self, actor_kind: str) -> None:
        assert (
            decide_route("send_proposal", actor_kind=actor_kind, pre_approved_by=OWNER)
            is Route.APPROVAL
        )

    @pytest.mark.parametrize("actor_kind", ["agent", "human"])
    def test_customer_visible_always_requires_approval(self, actor_kind: str) -> None:
        """The L1 floor is code, not config — pre-approval cannot bypass it."""
        assert (
            decide_route(
                "send_follow_up_email",
                actor_kind=actor_kind,
                pre_approved_by=OWNER,
            )
            is Route.APPROVAL
        )


class TestIdempotency:
    def test_key_is_deterministic(self) -> None:
        a = derive_idempotency_key("create_task", OWNER, {"title": "x"}, trigger_ref="t1")
        b = derive_idempotency_key("create_task", OWNER, {"title": "x"}, trigger_ref="t1")
        assert a == b

    def test_key_changes_with_payload(self) -> None:
        a = derive_idempotency_key("create_task", OWNER, {"title": "x"}, trigger_ref="t1")
        b = derive_idempotency_key("create_task", OWNER, {"title": "y"}, trigger_ref="t1")
        assert a != b

    def test_key_changes_with_trigger(self) -> None:
        a = derive_idempotency_key("create_task", OWNER, {"title": "x"}, trigger_ref="t1")
        b = derive_idempotency_key("create_task", OWNER, {"title": "x"}, trigger_ref="t2")
        assert a != b


class TestApproverGuard:
    def test_owner_may_execute_own_send(self) -> None:
        assert approver_may_execute(
            "send_follow_up_email",
            approver_user_id=OWNER,
            approver_role="sales_rep",
            subject_owner_user_id=OWNER,
        )

    def test_manager_may_execute_any_send(self) -> None:
        assert approver_may_execute(
            "send_follow_up_email",
            approver_user_id=OTHER,
            approver_role="sales_manager",
            subject_owner_user_id=OWNER,
        )

    def test_unrelated_rep_may_not_execute_send(self) -> None:
        """A peer rep approving someone else's customer email is forbidden."""
        assert not approver_may_execute(
            "send_follow_up_email",
            approver_user_id=OTHER,
            approver_role="sales_rep",
            subject_owner_user_id=OWNER,
        )

    def test_peer_rep_may_not_execute_others_internal_intent(self) -> None:
        """The old internal-intent carve-out let ANY rank-0 user execute
        someone else's pending agent work. One rule for every intent now:
        owner, on-behalf-of human, or manager+."""
        assert not approver_may_execute(
            "create_task",
            approver_user_id=OTHER,
            approver_role="sales_rep",
            subject_owner_user_id=OWNER,
        )

    def test_on_behalf_of_human_may_execute_internal_intent(self) -> None:
        assert approver_may_execute(
            "create_task",
            approver_user_id=OTHER,
            approver_role="sales_rep",
            subject_owner_user_id=OWNER,
            on_behalf_of_user_id=OTHER,
        )


class TestReviewerEditableWhitelist:
    """005 §6 approve-with-edit: which intents may a reviewer reword?

    Untested until 2026-07-28, when the UI was found to offer Edit on a
    follow-up email but NOT on a `send_proposal` — a USD 980k proposal the
    reviewer could approve but not fix. The engine had permitted it all along;
    only the frontend gate was narrow. These assertions are the server half of
    that contract; the client half is frontend/src/lib/approvals.test.ts, which
    pins the same two intents.
    """

    def test_exactly_the_two_customer_visible_text_sends(self) -> None:
        from src.services.action_engine import _REVIEWER_EDITABLE

        assert set(_REVIEWER_EDITABLE) == {"send_follow_up_email", "send_proposal"}

    def test_only_the_words_are_editable_never_the_wiring(self) -> None:
        """Recipient, deal and citations stay agent-set — a reviewer may change
        what it SAYS, never who it goes to.

        Asserted as the PRINCIPLE rather than as one literal field set. It was
        `== {"subject", "body_markdown"}`, which was true only while both
        intents happened to carry the same two text fields; when `send_proposal`
        gained an editable document (2026-08-30) that assertion failed on a
        change it should have permitted, while still not saying what the rule
        actually is. Naming the forbidden wiring is what catches the case that
        matters — a recipient or a deal id becoming reviewer-editable.
        """
        from src.services.action_engine import _REVIEWER_EDITABLE

        # Wiring: who it reaches, which record it belongs to, what it cites,
        # and whether it carries a file. None of these are the reviewer's words.
        FORBIDDEN = {
            "to_contact_id", "opportunity_id", "quote_id", "account_id",
            "lead_id", "subject_id", "subject_type", "evidence_refs",
            "citations", "attach_document",
        }
        # Human text — the only category a reviewer may amend.
        ALLOWED = {"subject", "body_markdown", "document_sections"}

        for intent_type, fields in _REVIEWER_EDITABLE.items():
            assert not (set(fields) & FORBIDDEN), (
                f"{intent_type}: wiring is reviewer-editable: "
                f"{sorted(set(fields) & FORBIDDEN)}"
            )
            assert set(fields) <= ALLOWED, (
                f"{intent_type}: {sorted(set(fields) - ALLOWED)} is editable but "
                "is not a known human-text field — add it to ALLOWED here only "
                "if a reviewer genuinely owns those words."
            )
            assert fields, intent_type

    def test_every_editable_intent_is_customer_visible(self) -> None:
        """The whole rationale for approve-with-edit is that a human owns the
        words that reach a customer. An internal intent has no business here."""
        from src.services.action_engine import _REVIEWER_EDITABLE, intent_spec

        for intent_type in _REVIEWER_EDITABLE:
            assert intent_spec(intent_type).customer_visible, intent_type
