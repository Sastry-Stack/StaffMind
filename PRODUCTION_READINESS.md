# Production Readiness Punch List

Audit run against StaffMind codebase before the first customer deploy.
Findings split by **what's been fixed inline** and **what only you can do**
(secret rotation, infra decisions, key vaulting).

Grouped by severity. Anything not addressed here has been either verified
non-issue or is a longer sprint of work outside a single review.

---

## ✅ Fixed inline (this session)

- **auth.py — defense-in-depth on dev-mock paths.** The two dev-only
  branches (accept-any-password on SSO-seeded users; JIT-provision
  unknown emails) now require BOTH `ENTRA_DEV_MOCK=true` AND
  `APP_ENV != "production"`. A single misconfigured env flag can no
  longer bypass auth.
- **auth.py — forgot-password dev_token gate.** The raw reset token in
  the response body is now gated on `SMTP_DEV_MOCK && !is_production`,
  not just `SMTP_DEV_MOCK`.
- **main.py — CORS `allow_headers` enumerated.** Was `["*"]` paired with
  `allow_credentials=True`. Now: `Authorization, Content-Type, Accept,
  X-Request-Id, X-Requested-With`.
- **health.py — NATS monitoring URL configurable via `NATS_MONITORING_URL`
  env.** Prior host-based derivation would hit the wrong port when NATS
  is external.
- **wipe_data.py, seed_demo_augment.py, qa_lifecycle.py — refuse-in-prod
  guard.** Each script now aborts on startup if `APP_ENV=production` OR
  `DATABASE_URL` contains an obviously-prod host signature (`.azure.com`,
  `rds.amazonaws`, `cloudsql`, `.prod.`). Prevents "developer runs
  `make wipe-*` from a laptop pointed at Azure Postgres".

---

## 🚨 CRITICAL — only you can action

### 1. Rotate every secret in `.env`

The following credentials are sitting in the working tree at
`c:\sandbox\staffmind\staffmind\.env`:

- Azure Postgres password (`S#ge#Pas$2026`)
- Azure Redis access key
- Microsoft Entra ID client secret
- Meilisearch master key
- MinIO / S3 secret access key
- JWT HS256 secret (`JWT_SECRET_KEY`)
- Anthropic API key (`sk-ant-api03-…`)

Even though `.env` is gitignored, treat every one of these as
**compromised** the moment they appeared on any dev laptop. Rotate all
of them in their respective consoles this week.

### 2. Point dev `DATABASE_URL` at local Postgres

Current dev `.env` line 24 points at:
```
DATABASE_URL=postgresql+asyncpg://…@pinacca-ai.postgres.database.azure.com:5432/…
```

That's real prod. `.env.example:24` already documents the safe form
(`@postgres:5432` inside docker, `@localhost:8710` from the host). Fix
your local `.env` to use one of those. The refuse-in-prod guard I added
to `wipe_data.py` etc. will now abort if you don't, but it's belt +
suspenders — the underlying pointer needs to move.

### 3. Move `secrets/jwt_private.pem` + `secrets/generated_secrets.txt` to Key Vault

Real RS256 private key + webhook shared-secrets sit unencrypted on
disk. `.env.production` also embeds the PEM inline (lines 62-113).

Fix:
- Store `jwt_private.pem` in Azure Key Vault (or your KMS)
- Set `JWT_PRIVATE_KEY_PATH=/run/secrets/jwt_private.pem` in prod, mount
  from the vault as a container secret at boot
- Remove the PEM from `.env.production` entirely
- Delete local `secrets/` files after teammates have rotated
- Same treatment for `WEBHOOK_SHARED_SECRETS`

### 4. Terminate TLS in front of the API

`docker-compose.prod.yml` publishes ports 8700 (API) and 8701 (SPA)
directly to the host. `settings.is_production` sets cookies with
`secure=True` which requires HTTPS — right now those cookies won't be
sent because the connection is plain HTTP.

Fix: run **nginx / Traefik / Azure Front Door / Cloudflare** in front,
terminating TLS. Don't expose port 8700 to the internet. Add HSTS and a
rate-limit ruleset (10 req/sec on `/api/v1/auth/*`).

### 5. SSO `state` parameter validation

`src/routers/auth.py:149` — the OAuth `state` param is not bound to a
per-browser value. This is an OIDC CSRF hole.

Fix: on `/auth/entra/authorize`, mint a random string, store it in a
signed httpOnly cookie **AND** in Redis with a 5-min TTL. On the
callback, compare the incoming `state` against both. This is ~30 lines
in `auth.py` + one Redis roundtrip.

---

## 🔥 HIGH — code fixes still needed

### 6. FX conversion in `cumulative_forecast` / `booked_revenue_runrate` / `quarterly_report`

`src/services/target_forecast_service.py:369-394, 417-424, 559-611`
sums `tcv_amount` and `target_amount` across rows **without currency
conversion**. A ₹1M INR opp and a $1M USD opp both add straight into
the same total. Any tenant with cross-currency data will see wrong
dashboards.

Fix: for each row, call `fx_rates.convert(from=row.currency,
to=settings.FX_BASE_CURRENCY, amount=row.tcv_amount)` before summing.
The FX rates service already exists (`src/integrations/fx_rates.py`).
Aim for ~30 lines of change + a test.

### 7. Hardcoded `limit=10_000` on hot-path queries

Locations:
- `src/routers/reports.py:50, 616, 968`
- `src/services/target_forecast_service.py:376, 408`
- `src/services/export_service.py:112, 133, 160, 232`

Silently truncates at 10,001 opportunities. A large tenant will see
subtly-wrong totals with no error.

Fix: replace client-side aggregation loops with SQL `SUM(...)` /
`COUNT(...)` queries. Or, for exports, stream via `yield_per(500)` so
we never hold the whole set in memory.

### 8. Rate limit on `/register`, `/local-login`, `/forgot-password`

Each hashes with bcrypt cost 12. Unlimited requests are a trivial
CPU-exhaustion DoS.

Fix: add `slowapi` (already commonly paired with FastAPI). 5 attempts /
minute / IP for auth endpoints; 3 / minute for register + forgot.

### 9. `/api/v1/health` full-status behind auth

`src/routers/health.py:160` returns whether MinIO / Meili / NATS /
Redis are reachable — useful reconnaissance for an attacker.

Fix: keep `/api/v1/health/liveness` public (LBs need it), but move
the full-status endpoint behind either an admin token or an internal-IP
allowlist.

### 10. `.env.production` embeds the JWT PEM inline

Lines 62-113 have the raw PEM as a multi-line env value. That
normalizes a bad pattern for the next teammate.

Fix: swap for `JWT_PRIVATE_KEY_PATH=/run/secrets/jwt_private.pem` and
mount from the vault. `stage_env_production.py` should generate the
path, not embed the key.

---

## 🟡 MEDIUM — cleanup / hardening for later

- **Alembic migration `0027_user_mfa.py:35`** — adds `mfa_enabled NOT
  NULL DEFAULT false` to `users` without an explicit `SET lock_timeout`.
  On a >100k user table this could block. Split into add-nullable →
  backfill → set NOT NULL, or add `SET lock_timeout='5s'` first.

- **X-Access-Token in SSO callback response header** (`auth.py:173`) —
  puts a JWT in a response header on a redirect. Headers get logged by
  proxies. Move to a JSON body on a subsequent call OR use an httpOnly
  cookie.

- **`TeamsCaptureCard` / `AdoptionTelemetryCard`** — you asked me to
  remove the UI row but the component definitions are still in
  `frontend/src/pages/Dashboard.tsx`. Dead code — delete on next
  Dashboard touch.

- **`FRONTEND_PORT` and `API_PORT`** in `docker-compose.prod.yml` — no
  need to publish these to the host at all when a reverse proxy fronts
  them. Remove the `ports:` sections; keep them container-network-only.

- **`.env.example`** — should probably ship a "known-safe dev" section
  with `DATABASE_URL=postgresql+asyncpg://pinacca:pinacca@postgres:5432/pinacca`
  and `APP_ENV=development` clearly at the top. New teammates default
  to the wrong values otherwise.

---

## Not addressed (out of scope for one session)

- **Test coverage** — I ran the existing QA packs after each change but
  didn't add new tests. Prod-ready CI would want ~80% coverage on
  `src/services/*` and integration tests on every endpoint.
- **OpenTelemetry / distributed tracing** — the audit found `otel-config.yaml`
  exists but doesn't verify prod endpoints resolve. Actual tracing infra
  is a separate deploy.
- **Vulnerability audit** — `npm audit` on the frontend, `safety` /
  `pip-audit` on the backend. Both easy to run; results depend on when.
- **Database backup / restore playbook** — no runbook exists for
  Postgres or MinIO restore. Should be a separate doc.

---

## Suggested order of operations

1. **Today**: rotate all secrets in `.env`. This is item #1 and it's the
   biggest gap.
2. **This week**: swap dev `DATABASE_URL` to local; deploy the
   refuse-in-prod guards (already in). Move `jwt_private.pem` to Key
   Vault.
3. **Before first customer**: TLS terminator + rate limits + SSO state
   validation + FX conversion fix.
4. **Post-launch**: hardcoded-limit cleanup, migration lock timeouts,
   telemetry infra, test coverage.

Nothing in this list requires a total rewrite. All of it is a normal
production-hardening sprint.
