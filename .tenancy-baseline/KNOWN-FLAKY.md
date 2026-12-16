# Known-flaky tests (measured, not assumed)

These fail intermittently for reasons unrelated to the multi-tenancy work. They
are listed separately from `backend-failing-*.txt` on purpose: a baseline entry
says "this is broken and we know", whereas a flaky entry says "this passes or
fails by timing, so its presence in a diff means nothing either way".

Collapsing the two would be the worse mistake — it would let a genuine
regression in one of these files hide behind "oh, that one's flaky".

## tests/integration/test_refresh_concurrency_live.py — the whole file

Measured 2026-09-30, 8 runs. Roughly 1 in 3 runs fails, and **a different test
fails each time**:

  - test_a_concurrent_refresh_does_not_revoke_other_devices
  - test_two_tabs_refreshing_at_once_both_survive
  - test_the_losing_tab_gets_a_usable_token

The file exercises a deliberate race — two tabs refreshing the same token
within the 15-second grace window — so which one loses is timing-dependent.

**Proven independent of the Phase 3 refresh change**: with
`src/services/auth_service.py` stashed to HEAD, the file still failed 1 of 4
runs. The org-status check added to `refresh_tokens` is not the cause.

## ~~test_lead_grid_live / test_opportunity_grid_live~~ — FIXED 2026-10-03

`::test_sort_by_account_name_ascending_and_descending`, both twins.

**The cause recorded here was wrong**, and the entry is kept rather than
deleted because being wrong in this file is the expensive kind: a genuine
regression can hide behind a flaky label, which is the exact thing the note at
the top of this file warns about.

It said "random account names occasionally collide". They cannot — the three
fixtures are `Mercury Systems <hex>`, `Zenith Partners <hex>` and
`Apex Logistics <hex>`, and those prefixes sort unambiguously.

The real cause was the LAST assertion in each test:

    fallback, _ = await svc.list(sort="not-a-column", ...)
    assert _mine(fallback) != alphabetical

An unrecognised sort key falls back to `created_at`, which is
`server_default=func.now()` — and in PostgreSQL `now()` is the TRANSACTION
timestamp, so all three rows inserted by the fixture share a byte-identical
value. The database is then free to return any of the 6 permutations, and
exactly one of them IS alphabetical. Predicted failure rate 1-in-6; measured
3 of 20 standalone runs.

Fixed by giving the rows distinct `created_at` values, which makes the
fallback deterministic and lets the assertion become POSITIVE (the exact
insertion order) instead of `!= alphabetical`, which every wrong order also
satisfies. Re-measured after the fix: **0 of 25 runs**, both twins.

## tests/test_phase5.py::test_phase5_audit_zero_phantoms

Shells out to `scripts/audit_fr_coverage.py`. Under pytest's captured stdout on
Windows the subprocess hits the cp1252 console encoding and dies in its reader
thread — the same root cause as its sibling `test_phase5_audit_zero_missing`,
which is already in the baseline.

Passes in isolation and at HEAD; fails only inside a full-suite run. Verified
2026-09-30 by running it alone (pass), at HEAD with the new role stashed
(pass), and with the role restored (pass).
