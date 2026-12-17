---
id: quote-narrative
name: Quote / Proposal Narrative
version: 1.0.0
autonomy: L1
customer_visible: true
prompt_version: quote.narrative.v1
implementation: src.services.quote_service:QuoteService
evaluation: tests/integration/test_mvp1_lifecycle_live.py
---
# Quote / Proposal Narrative

**Skill id:** `quote-narrative`  ·  **Autonomy ceiling:** L1  ·  **Customer-visible**

## Purpose
Draft the narrative for a proposal/quote grounded in the deal — for human review before it is sent to the customer.

## Inputs
An opportunity and its quote context.

## Outputs
A draft proposal narrative for approval.

## Guardrails
- Ground the narrative in the deal — no invented figures or terms.
- send_proposal is customer-visible → L1 in the engine, forever.

## Policies
- Quotes are a light RD §D artifact, not CPQ.

## Prompt
`quote.narrative.v1`

## Implementation
`src.services.quote_service:QuoteService`

## Evaluation
`tests/integration/test_mvp1_lifecycle_live.py`

## Examples
- Draft a proposal narrative for an opportunity in Proposing.
