# Deferred Requirements Registry

> Single source of truth for FR-IDs from the V&R that have been **consciously deferred** to a later phase. Phase-5 Upgrade 6 — Open Question Resolver Registry.
>
> Format is parsed by `scripts/audit_fr_coverage.py` — a deferral entry here moves an FR-ID to `🚫 Deferred` status. The audit otherwise treats unknown FR-IDs as Missing.
>
> **Every deferral MUST have**: deferred-to phase, business reason, PM + DA signed line. Without the signed line the parser still recognises it but the wave-pass closure will refuse to pass.

## FR-AC-08 — Buying-Committee Lite

**Deferred to:** Phase 6
**Reason:** V&R §4.2 explicitly lists Buying Committee modelling as "deliberately out of scope, this release". Open Question OQ-04 confirms deferral. Decision recorded in gap-analysis-2026-05-13.md §11 (recommend formal deferral). FR-AC-06 (multiple contacts, decision-maker flag) covers 80% of the workflow value; full committee model is a Phase 6 candidate when there is a concrete deal that demands it.
**Signed:** PM (Dr NN), DA (Claude cold-read) — 2026-05-13
