# DEPLOYED.md — what actually runs, and what to redeploy when

Durable note so this does not have to be rediscovered. `DEPLOYMENT.md` and
`DEPLOYMENT_CONTAINERS.md` describe how to deploy; this file records **what is
deployed** and **which containers a given change actually requires**.

Last confirmed: **2026-09-25** (SV, from the Validra environment view).

## The six containers deployed via Validra

`docker-compose.aca.yml` defines ten services. Only these six are deployed —
the rest (`postgres`, `nats`, `meilisearch`, `minio`, plus the observability
stack) are either managed Azure resources or local-only.

| Container | Contains app code? | Contains the iManner SDK wheel? | Forks? |
|---|---|---|---|
| `api` | yes | **yes** | no — uvicorn, async |
| `worker` | yes | **yes** | **yes** — Celery prefork, `--concurrency=4` |
| `beat` | yes | **yes** | yes — scheduler only, enqueues; the worker executes |
| `migrate` | yes | **yes** | no — one-shot job, runs and exits |
| `frontend` | static SPA + nginx | no | n/a |
| `redis` | no (broker/result backend) | no | n/a |

## The three environments

Confirmed 2026-09-25 from the Validra environment view. **UAT uses the `-test`
suffix, not `-uat`** — the single most common naming mistake here.

| | DEV | UAT / TEST | PROD |
|---|---|---|---|
| Container suffix | `-dev` | `-test` | `-prod` |
| Env label (Validra) | Pinacca-dev | PinaccaAI | prod |
| Resource group | `rg-val-dev-pinacca-dev` | `rg-val-test-pinaccaai` | `rg-val-prod` |
| Container Apps Env | `cae-val-dev-pinacca-dev` | `cae-val-test-pinacca…` | `cae-val-prod` |
| Log Analytics | `law-val-dev-pinacca-dev` | `law-val-test-pinacca…` | `law-val-prod` |
| PostgreSQL | `pg-val-dev-pinacca-dev…` | `pg-val-test-pinaccaa…` | `pg-val-prod` |
| Region | eastus2 | eastus2 | eastus2 |
| ACA env domain | `calmpebble-e8e246b6` | `orangestone-7c0f5453` | `purplecoast-a430b129` |
| Frontend | `ca-val-staffmind-frontend-dev.calmpebble-e8e246b6.eastus2.azurecontainerapps.io` | `ca-val-staffmind-frontend-test.orangestone-7c0f5453.eastus2.azurecontainerapps.io` | `ca-val-staffmind-frontend-prod.purplecoast-a430b129.eastus2.azurecontainerapps.io` |
| iManner slug | `staffmind-dev` | `staffmind-test` | `staffmind-prod` |

Each environment runs the same six container apps:
`redis` · `migrate` · `api` · `worker` · `beat` · `frontend`, named
`ca-val-staffmind-<service>-<suffix>`.

Note the resource groups do **not** follow one pattern — `rg-val-dev-pinacca-dev`,
`rg-val-test-pinaccaai`, `rg-val-prod`. You cannot derive one from another; use
the table. To re-check any of them:

```bash
az containerapp list --query "[?starts_with(name,'ca-val-staffmind')].{name:name, rg:resourceGroup}" -o table
```

### iManner application slugs

One slug per environment, plus a local one and an unsuffixed legacy entry:

| Slug | Source |
|---|---|
| `staffmind-dev` | DEV containers (created 2026-09-25) |
| `staffmind-test` | UAT/TEST containers |
| `staffmind-prod` | PROD containers |
| `staffmind-local` | a developer's laptop — **not** a deployed environment |
| `staffmind` | legacy/unsuffixed; predates the split |

**This is a known problem, not the intended design.** iManner's own guidance
(Hard Rule 7) is ONE `OBS_APPLICATION_ID` across every environment, with
`OBS_ENVIRONMENT` doing the separating — every event already carries
`environment: development|staging|production`. Five slugs means total AI spend
cannot be recomposed by any filter, and history already written cannot be
merged. Worth consolidating; each day of traffic widens the split.

## Which containers to redeploy for a given change

| Change | Redeploy |
|---|---|
| Backend Python under `src/` | `api`, `worker`, `beat` (+ `migrate` if it touches models) |
| Alembic migration | `migrate` first, then `api`, `worker`, `beat` |
| Frontend under `frontend/` | `frontend` |
| `vendor/` wheel bump (e.g. the iManner SDK) | `api`, `worker`, `beat`, `migrate` — all four install it |
| `pyproject.toml` dependency | `api`, `worker`, `beat`, `migrate` |
| Docs / tests only | none |

**Why all four for a wheel bump even when only one is broken.** The four
Dockerfiles are deliberately identical apart from their `CMD` — their own
comments say that is "the property that keeps 'it works in api but not worker'
bugs from appearing". Leaving one image on an older wheel reintroduces exactly
the class of bug the uniformity exists to prevent.

`redis` and `frontend` never need redeploying for a backend change. `redis`
holds no app code, and `frontend` is a separate build that only changes when
`frontend/` does.

## Deploy ordering

Nothing here requires a particular order **unless the change includes a
migration**. With a migration: `migrate` runs first, then the rest. Without one,
the containers can go in any sequence or all at once — there is no
old/new compatibility window to manage.

## Gotchas that have cost time before

- **A wheel bump is invisible without a rebuild.** `./src` is bind-mounted with
  `--reload` LOCALLY, so local code changes are live instantly — but the
  `vendor/` wheel is installed at image build time and is NOT mounted. A local
  `docker compose up` without `--build` keeps the old wheel.
- **`az containerapp compose create` replaces the env block.** A hand-applied
  env var (`OBS_ENABLED`, an API key) does not survive it. `scripts/aca_configure.sh`
  is what re-applies them; run it after any compose-driven recreate.
- **`beat` only schedules.** It enqueues tasks; the `worker` executes them. A
  job that never runs is usually a worker problem, not a beat one.
- **The iManner startup line is invisible in worker logs.** `observability_config`
  is imported at `src/jobs/celery_app.py:31`, before Celery configures logging,
  so its INFO success line hits Python's `lastResort` handler (WARNING-level)
  and is dropped. A FAILURE logs at WARNING and *would* appear. To see the
  success line, run inside the container:
  `python -c "import logging; logging.basicConfig(level=logging.INFO); import observability_config"`

## Verifying a deploy touched the right images

```bash
# SDK version actually inside a running container
docker exec <container> python -c "import observability_sdk as o; print(o.__version__, o.__file__)"

# Same, against an image before deploying
docker run --rm --entrypoint python <image> -c "import observability_sdk as o; print(o.__version__)"
```
