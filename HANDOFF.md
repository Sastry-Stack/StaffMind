# HANDOFF — session continuity (updated 2026-12-17)

`CLAUDE.md` is the LAW; this file is the STATE. Read it first when resuming, and update it at the end of any significant session.

## Where things stand

- **Git:** local repository, one baseline commit (`ad133db`, the code as handed over). Everything since is uncommitted by request. Nothing has been pushed. Local author is `StaffMind Dev <dev@staffmind.local>`.
- **Layout:** `backend/` (src, tests, alembic, scripts, pyproject, `.env`), `frontend/`, `deploy/` (Dockerfiles, compose files, `cloudbuild.yaml`), `docs/`, `apps/teams-bot/`. Tests live next to the source in `backend/tests`; tests that read the frontend or the Makefile use `REPO.parent`.
- **Env files:** `backend/.env` (real values, gitignored) from `backend/.env.example`; `frontend/.env.example` for the dev proxy target. Compose files read `../backend/.env`.
- **Code comments removed** from all Python and TypeScript. Kept on purpose: lint pragmas (`noqa`, `type:`, `eslint`, `@ts-`), and the `# SCOPE-EXEMPT` / `# WEBHOOK-EXEMPT` markers that `scripts/audit_tenancy.py` and `scripts/enforce_guardrails.py` read.
- **Phase wording removed** from tests, scripts, docs and agent version tags. Test files were renamed to describe behaviour (`test_lifecycle_closure_guards.py`, `test_tenancy_leaks.py`, and so on).
- **Design:** cobalt accent, cool-grey canvas, dark ink sidebar, Inter hosted locally. Tokens are in `frontend/src/index.css`. Routes are lazy-loaded; first-load JS is about 328 KB gzipped (was 799 KB).
- **Naming:** the generic word for the product category is "CRM" ("Not a CRM of records", "A traditional CRM vs an AI-native StaffMind"). "StaffMind" is the product name.
- **Deploy:** Vercel for `frontend/` and Cloud Run for the API. See `docs/DEPLOY.md`. `frontend/vercel.json` carries the placeholder `REPLACE-WITH-CLOUD-RUN-URL`. Azure Container Apps notes remain in `docs/DEPLOYMENT.md`.

## Old names kept on purpose

Do not rename these without a database migration or a change on the other system's side:

| Kept name | Why |
|---|---|
| tables `candor_sessions`, `candor_messages`; revision `0033_candor_sessions` | live schema and migration history |
| API prefix `/api/v1/candor` | clients call it |
| `ask_candor`, `candor:<id>`, `candor.turn`, `candor.runtime.v5` | IDs and audit strings already stored in rows |
| `sageit_*` in `0119_rename_db_functions` | renames DB functions in older databases |
| `*.crm.dynamics.com`, `crm-documents`, `ca-val-crm-*` | external systems and cloud resources |
| `crm_opportunity_id`, `crm_short_id` | keys in the payload sent to the Delivery PMO system |

## Verification state (2026-12-17)

- **Backend unit tests:** pass (2,262 passed, 5 skipped) from `backend/` after the restructure. Integration and isolation tests have not been run.
- **Tenancy lint:** `python scripts/audit_tenancy.py` reports OK (54 baselined violations).
- **Guardrails:** `python scripts/enforce_guardrails.py` fails several gates that predate this cleanup or came from removing docstrings: model "Spec:" anchors, `PROGRESS-CODE.md`, two integrations without a degraded-mode raise, the entity-service map, and the agent class contract. Decide whether to fix or retire each gate.
- **Frontend:** build passes; 1,548 of 1,549 tests pass (the failure, `CloseDealDialog`, predates this work); `tsc` reports 43 errors, same as before.
- **Local run:** API on 8700 and Vite on 8701 ran against an embedded Postgres with stubbed `pg_trgm` and `uuid-ossp`. Sign-in and the main list endpoints returned 200. No screen was viewed in a browser. Docker builds have not been run.

## Dev machine notes

- Node lives at `C:\Program Files\nodejs`. In Git Bash: `export PATH="/c/Program Files/nodejs:$PATH"`, then run tools as `node node_modules/<pkg>/…` from `frontend/`.
- Use `PYTHONIOENCODING=utf-8` for `enforce_guardrails.py` on Windows. Scripts in `backend/scripts` need `PYTHONPATH=.` when run from `backend/`.
- No Docker, `psql` or cloud CLIs on this machine. For a real database use Docker Desktop, PostgreSQL 16 with `pgvector`, `pg_trgm` and `uuid-ossp`, or a hosted Postgres URL.
- Do not use the keys in `backend/.env` for local runs. Use `LLM_PROVIDER=mock` and blank keys.

## Open items

- Decide the `enforce_guardrails.py` gates.
- Replace about 218 hard-coded colour classes (for example `bg-red-100`) with design tokens.
- Find the static recharts import that makes the charts chunk load on first paint.
- Look at every main screen in a browser.
- Run integration tests and the Docker builds against a real Postgres.
- Remove the roadmap section and phase wording from `docs/StaffMind_Vision_and_Requirements_v2.md`.
- First real commit, when asked.
