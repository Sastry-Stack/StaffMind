# Session handoff — 2026-12-16 (rebrand + cleanup)

Product is **StaffMind**, company is **Pinacca**, the assistant is **Ask StaffMind**.
Retired names are listed (split, on purpose) in `tests/test_brand_consistency.py::RETIRED`.
This file names no retired brand. Delete it before the repo is shared outside the team.

## Repo state: read this first

- **There is no `.git` directory.** It was removed during the session (not by this
  session). No history, no branches, no way to diff or revert. Take a copy before
  large changes.
- **Other Claude sessions were editing this folder at the same time.** One of them
  rewrote 224 files at 22:46 and undid part of this work. Before trusting anything
  below, make sure only one session is editing `crm_main`.
- **No backup exists.** A pre-squash backup was deleted at the user's request.

## What changed

1. **Renamed everywhere** (code, config, tests, docs, file names): company → Pinacca
   (email domain `pinacca.com`), product → StaffMind, assistant → Ask StaffMind.
   - API route: `/api/v1/ask-staffmind` (frontend `lib/api/endpoints.ts` updated).
   - Tables: `staffmind_sessions`, `staffmind_messages`.
   - Agent ids: `ask_staffmind`, `ask_staffmind.draft_follow_up`, `ask_staffmind:pipeline_query`.
   - Prompt version: `staffmind.runtime.v5` (hash pinned in `tests/test_staffmind_prompt.py`;
     `SKILL.md` files regenerated from their specs).
   - DB functions: `pinacca_normalize_name`, `pinacca_audit_immutable`.
   - Storage container default: `staffmind-documents`.
   - Azure sandbox app prefix: `ca-val-staffmind-`.
   - Delivery PMO handoff payload: `staffmind_opportunity_id`, `staffmind_short_id`.
2. **"divisions" wording restored.** A blanket CRM → StaffMind replace had turned the
   plural (meaning the org's divisions, Services / Talent Solutions) into "StaffMinds".
   Fixed to "divisions": `OrgDivisionsControl`, `org-divisions` test id,
   `PlatformOrgsPanel.divisions.test.tsx`, `division.orgDivisions.test.ts`,
   `tests/integration/test_org_division_access_live.py`.
3. **Migrations squashed** into one file: `alembic/versions/0001_baseline.py`
   (full schema plus seed rows: platform org, its email domain, 32 industry types).
   It was verified by running the old 120-migration chain and the baseline on two
   empty databases and diffing `pg_dump` output. They were identical apart from how
   Postgres prints equivalent `CHECK ... IN` expressions.
4. **Removed:**
   - Observability: the LLM-observability SDK and its `OBS_*` settings, OpenTelemetry
     tracing, Prometheus metrics, and the Grafana / Prometheus / OTel-collector
     containers.
   - Logos and favicons: the UI and emails show the name as text.
   - Env files other than `.env.example`.
   - Brand decks, PDFs and data sheets.

## Must do before the next deploy

- **Existing databases:** run `alembic stamp 0001_baseline` once. Their schema already
  matches, but they record a revision that no longer exists, so they cannot upgrade.
  After the rename, the old tables and functions in those databases are still under
  their old names. Rename them by hand: `ALTER TABLE ... RENAME`, recreate the two
  functions, and re-point `trg_audit_logs_immutable`.
- **External contracts changed.** Coordinate each of these:
  - API path `/api/v1/ask-staffmind` (any client other than this frontend).
  - The PMO handoff field names.
  - `pinacca.com` sign-in and email domains (SSO, seeded users).
  - Azure resource and container-app names.
  - The storage container name.
- **Microsoft Dynamics hostnames (`*.crm.dynamics.com`) are left alone on purpose.**
  They are Microsoft's addresses.

## Verification status

- Backend unit tests (`pytest tests --ignore=tests/integration`): last full run was
  2,284 passed, 4 failed, all 4 also failing on the pre-session code
  (`test_agents_shape`, `test_currency_list_parity`, `test_phase2_followups`,
  `test_phase5`: Windows encoding and environment). **Not re-run after the final
  "candor" / "divisions" fixes.** Run it.
- Frontend: `npm run type-check` and `npm run build` passed before the final fixes;
  **re-run both, plus `npx vitest run`.** One known failure is environmental:
  `CloseDealDialog` expects US digit grouping and this machine uses Indian.
- Integration tests: not run (no Postgres with pgvector available here).

## Running locally

- Docker Desktop is installed but **cannot start: the Windows "Virtual Machine
  Platform" feature is off.** Enable it (admin + reboot). Then, in this folder:
  `docker compose --profile app up -d --build`, and open http://localhost:8701.
- `.env` was created from `.env.example`.
- Without Docker, a portable PostgreSQL 16 exists at `Workspace/Project1/.tools/pgsql`,
  but it has no pgvector, which the baseline requires.

## Open items

- The Teams bot still uses its own older assistant name: `apps/teams-bot`, the
  `/api/v1/agents/ask-...` alias route, and `tests/integration/test_*_consolidation_live.py`.
  Renaming it touches the Teams app manifest.
- Some prose produced by the blanket CRM → StaffMind replace may read oddly ("a
  StaffMind" used as a generic noun). Search for `a StaffMind` / `the StaffMind` and
  reword.
- `docs/` still describes removed observability in places. The repo folder itself
  is still named `crm_main`.
