---
id: draft-follow-up
name: Draft Follow-up Email
version: 1.0.0
autonomy: L1
customer_visible: true
prompt_version: scribe.follow_up.v2
implementation: src.agents.skill_follow_up:draft_follow_up_email
evaluation: tests/integration/test_action_engine_live.py
---
# Draft Follow-up Email

**Skill id:** `draft-follow-up`  ·  **Autonomy ceiling:** L1  ·  **Customer-visible**

## Purpose
Draft a short, professional post-meeting follow-up grounded in the meeting summary and commitments — for human review before any send.

## Inputs
A meeting summary and extracted commitments.

## Outputs
A draft {subject, body_markdown} for approval.

## Guardrails
- Ground every claim in the summary/commitments — invent nothing.
- Injection fencing on untrusted content (H-7).
- Human approval before any send; the L1 floor lives in the engine.

## Policies
- One skill, two callers (Scribe + Ask StaffMind) — no second drafter.

## Prompt
`scribe.follow_up.v2`

## Implementation
`src.agents.skill_follow_up:draft_follow_up_email`

## Evaluation
`tests/integration/test_action_engine_live.py`

## Examples
- Post-meeting draft recapping key points + owed next steps.
