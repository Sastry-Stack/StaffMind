---
id: person-research
name: Person Research
version: 1.0.0
autonomy: L0
customer_visible: false
prompt_version: researcher.person.v2
implementation: src.services.research_runner:ResearchRunner
evaluation: tests/integration/test_research_people_live.py
---
# Person Research

**Skill id:** `person-research`  ·  **Autonomy ceiling:** L0

## Purpose
Research a person in their professional role from public sources and file the findings, each with its source and date, for a person to read.

## Inputs
A person (a contact or a lead's prospect), their company, and the trigger.

## Outputs
Cited facts on role and background, and their talks and posts, on the brief.

## Guardrails
- Public professional sources only; LinkedIn is excluded on every search.
- A fact without a source URL and a date is never stored.
- Never researched on a schedule; research goes when the person goes.

## Policies
- Gated by the org's research switch and its own person research switch.
- A person's cost counts toward their company's monthly cap.

## Prompt
`researcher.person.v2`

## Implementation
`src.services.research_runner:ResearchRunner`

## Evaluation
`tests/integration/test_research_people_live.py`

## Examples
- A new contact is added: their role and career fill in with sources.
