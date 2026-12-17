---
id: account-enrichment
name: Account & Contact Enrichment
version: 1.0.0
autonomy: L1
customer_visible: false
prompt_version: none
implementation: src.agents.agt_01_enrichment:EnrichmentAgent
evaluation: tests/integration/test_enrichment_execution_live.py
---
# Account & Contact Enrichment

**Skill id:** `account-enrichment`  ·  **Autonomy ceiling:** L1

## Purpose
Propose enrichment of an account/contact from evidence, applied through the governed engine on approval.

## Inputs
An account (or contact) to enrich.

## Outputs
An enrichment proposal (applied via the engine on approval).

## Guardrails
- Enrichment is applied via the engine's apply_enrichment intent.
- Human approves the AGT-01 decision before the write.

## Policies
- Iron-Rule-4 scoped; audited application.

## Prompt
Deterministic / multi-prompt capability — no single versioned prompt.

## Implementation
`src.agents.agt_01_enrichment:EnrichmentAgent`

## Evaluation
`tests/integration/test_enrichment_execution_live.py`

## Examples
- Enrich an account's firmographics from evidence, on approval.
