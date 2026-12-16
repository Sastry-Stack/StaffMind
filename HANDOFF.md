# HANDOFF — session continuity (updated 2026-12-16)

`CLAUDE.md` is the LAW; this file is the STATE. Read it first when resuming, and update it at the end of any significant session.

## Where things stand

- **No version control.** The old Git history, branches and remote were deleted on 2026-12-16; the folder is a plain directory. Run `git init` before the next change and set `user.name` / `user.email` first (none is set on this machine). `.gitignore` already keeps `.env` out.
- **Rebrand complete.** Candor, CRM and Revenue OS were renamed to StaffMind in text, code identifiers and file names:
  - backend: `src/services/staffmind_rules.py`, `src/services/ask_staffmind_service.py`, `src/routers/staffmind.py`, `src/models/staffmind_session.py`
  - frontend: `src/components/staffmind/StaffMindDock.tsx`, `OrgStaffMindsControl`, test ids `org-staffmind-*`
  - tests: `test_staffmind_*.py`, `test_ask_staffmind_live.py`, `test_org_staffmind_access_live.py`
  - Browser storage keys were renamed too (remembered login email, theme, tour/day-0 flags), so those reset once per user.
- **Removed from the repo:** `docs/`, `demo_artifacts/`, `marketing_launch/`, `marketing_teaser_candor/`, `films/`, `scenes.js`, `video.config.json`, the staffing PDFs, old session notes (`SESSION-HANDOFF-2026-09-25.md`, `pending.md`), `GAP_ANALYSIS_AND_REBUILD_PROPOSAL_2026-07-02.md`, `BASELINE-COVERAGE.json`, build output and caches. No code reads any of them; comments and `spec_doc=` labels in `src/agents/registry.py` still name some of those paths as text.
- Section references in `CLAUDE.md` such as "RD §C", "004 §12" or "ADR-008" point at design documents that no longer exist; the rule text in `CLAUDE.md` is the authority.

## Old names kept on purpose

Do not rename these without a database migration or a change on the other system's side:

| Kept name | Why |
|---|---|
| tables `candor_sessions`, `candor_messages`; alembic revision `0033_candor_sessions` | live database schema and migration history |
| API prefix `/api/v1/candor` | the frontend and any client call it |
| `ask_candor`, `candor:<id>`, `candor.turn`, `candor.runtime.v5` | IDs, refs and audit/prompt-version strings already stored in rows |
| `sageit_*` in `alembic/versions/0119_rename_db_functions.py` | renames DB functions in databases created before the rebrand |
| `*.crm.dynamics.com`, `crm-documents`, `ca-val-crm-*` | names of external systems and cloud resources |
| `crm_opportunity_id`, `crm_short_id` | keys in the payload sent to the Delivery PMO system |

`tests/test_brand_consistency.py` still lists retired names (split strings) so they cannot creep back in.

## Verification state (2026-12-16)

- **Frontend tests:** 1,544 of 1,545 pass. The one failure, `CloseDealDialog.test.tsx` › "names the ceiling when the amount is too large for the column", also fails on the pre-rebrand code (number formatting).
- **Frontend types:** `tsc -p tsconfig.app.json --noEmit` reports 43 errors, identical to the pre-rebrand code (e.g. `Settings.tsx` `UserDetail` fields, `RevenueAttainment.tsx` `Currency`, `LeadsGrid.tsx` `RowAction`).
- **Backend:** all Python compiles and every `src.*` import resolves as before; pytest was **not** run here (Python dependencies are not installed on this machine). Use the Docker quickstart in `CLAUDE.md`.

## Dev machine notes

- Node lives at `C:\Program Files\nodejs` and is not on the Git Bash PATH. Prefix `export PATH="/c/Program Files/nodejs:$PATH"`, then run `node node_modules/typescript/bin/tsc …` or `node node_modules/vitest/vitest.mjs run …` from `frontend/`.
- `git` is available in Git Bash but not in PowerShell.
- Azure DevOps sign-in via Git Credential Manager picks up the personal Microsoft account signed in to Windows; that account is not in the organisation's tenant.

## Open items

- `git init` and a first commit.
- `CLAUDE.md` wording reads oddly in places after the blanket rename (e.g. "Not a StaffMind of records").
- The 43 pre-existing type errors and the one failing frontend test.
- `src/lib/division.orgStaffMinds.test.ts` was renamed to `division.orgDivisions.test.ts` outside this session during the test run (it passes); check nothing else is editing the folder at the same time.
