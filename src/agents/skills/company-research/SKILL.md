---
id: company-research
name: Company Research
version: 1.0.0
autonomy: L0
customer_visible: false
prompt_version: researcher.company.v7
implementation: src.services.research_runner:ResearchRunner
evaluation: tests/integration/test_research_run_live.py
---
# Company Research

**Skill id:** `company-research`  ·  **Autonomy ceiling:** L0

## Purpose
Research a company from public sources and file the findings, each with its source and date, for a person to read and choose from.

## Inputs
A company (an account) and the trigger that asked for the run.

## Outputs
Cited facts, news items and competitors on the company's brief.

## Guardrails
- A fact without a source URL and a date is never stored.
- Research never writes to a record; Use this is a human action.

## Policies
- Gated by the org's research switch and monthly budget.

## Prompt
`researcher.company.v7`

## Implementation
`src.services.research_runner:ResearchRunner`

## Evaluation
`tests/integration/test_research_run_live.py`

## Examples
- A new account is added: its brief fills in with cited facts.
