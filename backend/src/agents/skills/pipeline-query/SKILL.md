---
id: pipeline-query
name: Pipeline Q&A
version: 1.0.0
autonomy: L0
customer_visible: false
prompt_version: none
implementation: src.services.pipeline_query:answer_pipeline_question
evaluation: tests/integration/test_mudila_consolidation_live.py
---
# Pipeline Q&A

**Skill id:** `pipeline-query`  ·  **Autonomy ceiling:** L0

## Purpose
Translate a natural-language pipeline/forecast question into a verified structured query over the scoped read services, and render the result — clarifying instead of guessing when unsure.

## Inputs
A natural-language question.

## Outputs
A structured answer + citations, or a clarifying question.

## Guardrails
- Verified query shapes only; executor is read-only.
- Low self-assessed confidence routes to disambiguation (FR-NLP-05).
- Every answer carries a citations list (FR-NLP-04).

## Policies
- Iron-Rule-4 scoped at the SQL layer.

## Prompt
Deterministic / multi-prompt capability — no single versioned prompt.

## Implementation
`src.services.pipeline_query:answer_pipeline_question`

## Evaluation
`tests/integration/test_mudila_consolidation_live.py`

## Examples
- "how many open deals do I have?" → count, cited.
