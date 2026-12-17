---
id: revenue-review
name: Revenue Controller Review
version: 1.0.0
autonomy: L0
customer_visible: false
prompt_version: revenue_controller.read.v1
implementation: src.services.revenue_controller_service:RevenueControllerService
evaluation: tests/integration/test_revenue_controller_live.py
---
# Revenue Controller Review

**Skill id:** `revenue-review`  ·  **Autonomy ceiling:** L0

## Purpose
Portfolio-level revenue reasoning: pace vs plan, coverage, concentration, commit health — the CRO's read with evidence, and movement between snapshots.

## Inputs
The book of business (fiscal year; optional movement flag).

## Outputs
Evidence-cited insights + narrative; snapshot-diff movement.

## Guardrails
- Consumes the Formula Library — never re-derives revenue math.
- Movement is a diff of the snapshot cadence, not polling.
- No write path to revenue, forecasts, targets, or actuals.

## Policies
- Leadership-scoped read.

## Prompt
`revenue_controller.read.v1`

## Implementation
`src.services.revenue_controller_service:RevenueControllerService`

## Evaluation
`tests/integration/test_revenue_controller_live.py`

## Examples
- "how's the book pacing?" → pace/coverage/commit, cited.
