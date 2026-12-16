---
id: meeting-scribe
name: Meeting Scribe
version: 1.0.0
autonomy: L1
customer_visible: false
prompt_version: none
implementation: src.services.transcript_service:TranscriptService
evaluation: tests/integration/test_journey_001_live.py
---
# Meeting Scribe

**Skill id:** `meeting-scribe`  ·  **Autonomy ceiling:** L1

## Purpose
Turn a meeting transcript into a persisted summary, extract commitments as governed task proposals, and prepare a follow-up draft — the post-meeting autonomy loop.

## Inputs
A meeting transcript (autonomous ingest or manual capture).

## Outputs
A summary, commitment task proposals, and a follow-up draft.

## Guardrails
- No direct ActionItem writes — tasks land via the engine only.
- Consent fail-closed before processing.
- Injection fencing on transcript content (H-7).
- Auto-anchor to a deal is audited; never guessed (single-match only).

## Policies
- Customer-visible sends carry the permanent L1 floor.

## Prompt
Deterministic / multi-prompt capability — no single versioned prompt.

## Implementation
`src.services.transcript_service:TranscriptService`

## Evaluation
`tests/integration/test_journey_001_live.py`

## Examples
- Zoom/Teams/phone notes → summary + tasks + draft.
