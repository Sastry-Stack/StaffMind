---
id: revenue-analysis
name: Deep Revenue Analysis (Analyst)
version: 1.0.0
autonomy: L0
customer_visible: false
prompt_version: analyst.v1
implementation: src.services.analyst_service:AnalystService
evaluation: tests/integration/test_analyst_live.py
---
# Deep Revenue Analysis (Analyst)

**Skill id:** `revenue-analysis`  ·  **Autonomy ceiling:** L0

## Purpose
The researcher: multi-step, evidence-cited analysis of the user's revenue picture (pipeline, forecast, deals, accounts, trends), composed into a structured executive report.

## Inputs
An analysis question, plus an optional scope hint.

## Outputs
A cited markdown report: executive summary, findings, ranked recommendations.

## Guardrails
- Read-only tool surface — no governed-write tools exist for it.
- Every claim grounded in tool evidence; honest-empty when none.
- Recommendations are suggestions; any action routes through the engine.

## Policies
- Self-scoped; leadership-gated tools refuse a rep honestly.
- Never mutates business state (audited analyst.analyze rows only).

## Prompt
`analyst.v1`

## Implementation
`src.services.analyst_service:AnalystService`

## Evaluation
`tests/integration/test_analyst_live.py`

## Examples
- "why is Q3 forecast slipping?" → cited findings + recommendations.
