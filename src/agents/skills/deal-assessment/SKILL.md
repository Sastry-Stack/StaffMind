---
id: deal-assessment
name: Deal Coach Assessment
version: 1.0.0
autonomy: L0
customer_visible: false
prompt_version: deal_coach.read.v1
implementation: src.services.deal_coach_service:DealCoachService
evaluation: tests/integration/test_deal_coach_live.py
---
# Deal Coach Assessment

**Skill id:** `deal-assessment`  ·  **Autonomy ceiling:** L0

## Purpose
Continuous, event-driven deal reasoning: deterministic signals and evidence-cited risks, narrated as a sales director's read.

## Inputs
An opportunity (or the user's open-deal set).

## Outputs
Evidence-cited risks, coaching, and a worry ranking.

## Guardrails
- Signals/risks are deterministic over evidence; the LLM only narrates.
- Notify only on NEW high risks (no nagging).

## Policies
- Resulting work flows through the Action Execution Engine.

## Prompt
`deal_coach.read.v1`

## Implementation
`src.services.deal_coach_service:DealCoachService`

## Evaluation
`tests/integration/test_deal_coach_live.py`

## Examples
- "what's at risk on this deal?" → cited risks + coaching.
