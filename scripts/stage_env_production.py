"""Stage a `.env.production` file by combining:

  • The cryptographic secrets we can safely generate locally (RSA private
    key for JWT RS256, plus 32-byte random keys for MEILI and the
    webhook shared secrets).
  • Clearly marked `<<<FILL_IN: …>>>` placeholders for the values only
    the infrastructure team knows (Azure resource hostnames, Entra app
    creds, vendor API keys, etc.).

Run once after `openssl genrsa` has populated `secrets/jwt_private.pem`
and `scripts` has generated `secrets/generated_secrets.txt`. The output
file (`.env.production`) is gitignored.
"""

from __future__ import annotations

import re
import pathlib


def _read_kv(path: pathlib.Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        k, _, v = line.partition("=")
        out[k] = v
    return out


def main() -> None:
    secrets_map = _read_kv(pathlib.Path("secrets/generated_secrets.txt"))
    jwt_pem = pathlib.Path("secrets/jwt_private.pem").read_text().rstrip()

    lines: list[str] = [
        "# " + "=" * 73,
        "# .env.production — STAGED file with generated cryptographic secrets +",
        "# clearly-marked <<<FILL_IN>>> placeholders for infrastructure values.",
        "#",
        "# WORKFLOW:",
        "#   1. Replace every <<<FILL_IN>>> below with the real value from your",
        "#      Azure / cloud provisioning.",
        "#   2. Move every Key-Vault-bound value into Azure Key Vault and",
        "#      reference it via Container Apps secretRef. The literal values",
        "#      in this file should NEVER be deployed verbatim.",
        "#   3. Boot with APP_ENV=production. _enforce_production_safety in",
        "#      src/core/config.py will fail-fast on any unsafe value.",
        "#",
        "# This file is gitignored (.gitignore line 21).",
        "# " + "=" * 73,
        "",
        "# --- Application ----------------------------------------------------------",
        "APP_NAME=staffmind",
        "APP_ENV=production",
        "APP_LOG_LEVEL=INFO",
        "APP_HOST=0.0.0.0",
        "APP_PORT=8700",
        "# Comma-separated; the public frontend origin(s). NO wildcards.",
        "APP_CORS_ORIGINS=<<<FILL_IN: https://staffmind.pinacca.com>>>",
        "",
        "# --- PostgreSQL (Azure Database for PostgreSQL Flexible Server) ----------",
        "POSTGRES_DB=<<<FILL_IN: e.g. staffmind_prod>>>",
        "POSTGRES_USER=<<<FILL_IN: e.g. pinacca_app>>>",
        "POSTGRES_PASSWORD=<<<FILL_IN: from Key Vault>>>",
        "POSTGRES_HOST=<<<FILL_IN: e.g. staffmind-prod.postgres.database.azure.com>>>",
        "POSTGRES_PORT=5432",
        "DATABASE_URL=postgresql+asyncpg://${POSTGRES_USER}:${POSTGRES_PASSWORD}@${POSTGRES_HOST}:5432/${POSTGRES_DB}?ssl=require",
        "DATABASE_URL_SYNC=postgresql://${POSTGRES_USER}:${POSTGRES_PASSWORD}@${POSTGRES_HOST}:5432/${POSTGRES_DB}?sslmode=require",
        "",
        "# --- Redis (Azure Cache for Redis) — TLS on 6380 -------------------------",
        "REDIS_URL=<<<FILL_IN: rediss://:<accesskey>@<name>.redis.cache.windows.net:6380/0>>>",
        "REDIS_CACHE_TTL_SECONDS=300",
        "",
        "# --- NATS — separate Container App or Synadia Cloud ----------------------",
        "NATS_URL=<<<FILL_IN: nats://pinacca-nats.internal:4222>>>",
        "NATS_STREAM_NAME=staffmind_events_prod",
        "",
        "# --- Meilisearch — self-hosted Container App or Meilisearch Cloud --------",
        "MEILI_HOST=<<<FILL_IN: https://pinacca-meili.internal>>>",
        f"MEILI_MASTER_KEY={secrets_map['MEILI_MASTER_KEY']}  # GENERATED; move to Key Vault",
        "",
        "# --- Object storage (Azure Blob via S3 API, or hardened MinIO) -----------",
        "S3_ENDPOINT=<<<FILL_IN: https://<account>.blob.core.windows.net>>>",
        "S3_BUCKET=<<<FILL_IN: e.g. staffmind-prod>>>",
        "S3_ACCESS_KEY=<<<FILL_IN: from Key Vault>>>",
        "S3_SECRET_KEY=<<<FILL_IN: from Key Vault>>>",
        "S3_REGION=<<<FILL_IN: e.g. eastus>>>",
        "",
        "# --- Auth (JWT) — RS256, private key PEM ---------------------------------",
        "JWT_ALGORITHM=RS256",
        "JWT_ACCESS_TOKEN_MINUTES=15",
        "JWT_REFRESH_TOKEN_DAYS=7",
        "# GENERATED keypair (secrets/jwt_private.pem + secrets/jwt_public.pem).",
        "# Pydantic-settings supports multi-line values when wrapped in double quotes;",
        "# in production prefer mounting the PEM at /run/secrets/jwt_private.pem and",
        "# referencing it that way (see DEPLOYMENT.md §2).",
        'JWT_SECRET_KEY="' + jwt_pem + '"',
        "",
        "# --- Entra ID SSO — production app registration (NOT the dev tenant) ----",
        "ENTRA_TENANT_ID=<<<FILL_IN: production tenant id>>>",
        "ENTRA_CLIENT_ID=<<<FILL_IN: production app client id>>>",
        "ENTRA_CLIENT_SECRET=<<<FILL_IN: from Key Vault, rotate yearly>>>",
        "ENTRA_REDIRECT_URI=<<<FILL_IN: https://staffmind.pinacca.com/api/v1/auth/sso/callback>>>",
        "ENTRA_DEV_MOCK=false",
        "",
        "# --- LLM provider — Anthropic Claude (prod workspace, spend cap) --------",
        "LLM_PROVIDER=claude",
        "ANTHROPIC_API_KEY=<<<FILL_IN: production workspace key from console.anthropic.com>>>",
        "",
        "# --- Integrations (each *_DEV_MOCK=false in production) -----------------",
        "# Microsoft Graph — Teams channels + Outlook email",
        "GRAPH_DEV_MOCK=false",
        "GRAPH_TENANT_ID=<<<FILL_IN_IF_ENABLED>>>",
        "GRAPH_CLIENT_ID=<<<FILL_IN_IF_ENABLED>>>",
        "GRAPH_CLIENT_SECRET=<<<FILL_IN_IF_ENABLED>>>",
        "GRAPH_OPPORTUNITY_TEAM_ID=<<<FILL_IN_IF_ENABLED>>>",
        "",
        "# SMTP fallback email",
        "SMTP_DEV_MOCK=false",
        "SMTP_HOST=<<<FILL_IN_IF_ENABLED>>>",
        "SMTP_PORT=587",
        "SMTP_USERNAME=<<<FILL_IN_IF_ENABLED>>>",
        "SMTP_PASSWORD=<<<FILL_IN_IF_ENABLED>>>",
        "SMTP_FROM_ADDRESS=no-reply@pinacca.com",
        "",
        "# Webhook shared secrets — GENERATED",
        f"EMAIL_INBOUND_SHARED_SECRET={secrets_map['EMAIL_INBOUND_SHARED_SECRET']}",
        f"GRAPH_TEAMS_BOT_WEBHOOK_SECRET={secrets_map['GRAPH_TEAMS_BOT_WEBHOOK_SECRET']}",
        f"GRAPH_MEETING_WEBHOOK_SECRET={secrets_map['GRAPH_MEETING_WEBHOOK_SECRET']}",
        f"CLAIM_WEBHOOK_SECRET={secrets_map['CLAIM_WEBHOOK_SECRET']}",
        "",
        "# Dynamics 365 (one-time migration connector)",
        "DYNAMICS_DEV_MOCK=false",
        "DYNAMICS_TENANT_ID=<<<FILL_IN_IF_ENABLED>>>",
        "DYNAMICS_CLIENT_ID=<<<FILL_IN_IF_ENABLED>>>",
        "DYNAMICS_CLIENT_SECRET=<<<FILL_IN_IF_ENABLED>>>",
        "DYNAMICS_BASE_URL=<<<FILL_IN_IF_ENABLED>>>",
        "",
        "# Meeting-recording providers",
        "FIREFLIES_DEV_MOCK=false",
        "FIREFLIES_API_KEY=<<<FILL_IN_IF_ENABLED>>>",
        "NOTION_DEV_MOCK=false",
        "NOTION_API_KEY=<<<FILL_IN_IF_ENABLED>>>",
        "",
        "# Delivery PMO MIS — Book-of-Business feed",
        "DELIVERY_PMO_DEV_MOCK=false",
        "DELIVERY_PMO_BASE_URL=<<<FILL_IN_IF_ENABLED>>>",
        "DELIVERY_PMO_API_TOKEN=<<<FILL_IN_IF_ENABLED>>>",
        "",
        "# Claim (CLM) — contract status",
        "CLAIM_DEV_MOCK=false",
        "CLAIM_BASE_URL=<<<FILL_IN_IF_ENABLED>>>",
        "CLAIM_API_TOKEN=<<<FILL_IN_IF_ENABLED>>>",
        "",
        "# FX rates — multi-currency roll-up",
        "FX_DEV_MOCK=false",
        "FX_PROVIDER=openexchangerates",
        "FX_API_KEY=<<<FILL_IN_IF_ENABLED>>>",
        "",
        "# --- Business config -----------------------------------------------------",
        "STALE_LEAD_SLA_DAYS=7",
        "STALE_STAGE_SLA_DAYS_QUALIFYING=14",
        "STALE_STAGE_SLA_DAYS_DEVELOPING=21",
        "STALE_STAGE_SLA_DAYS_PROPOSING=21",
        "STALE_STAGE_SLA_DAYS_CLOSING=30",
        "PROMISE_FLAG_DEFAULT=false",
        "",
    ]

    out_path = pathlib.Path(".env.production")
    out_path.write_text("\n".join(lines))

    text = out_path.read_text()
    placeholders = re.findall(r"<<<FILL_IN[^>]*>>>", text)
    required = sum(1 for p in placeholders if not p.endswith("_IF_ENABLED>>>"))
    optional = sum(1 for p in placeholders if p.endswith("_IF_ENABLED>>>"))

    print(f"Staged {out_path}")
    print("  RSA private key embedded inline (JWT_SECRET_KEY)")
    print("  5 random secrets embedded (MEILI + EMAIL + 3 webhook)")
    print(f"  Required placeholders to fill   : {required}")
    print(f"  Optional placeholders (per-integration): {optional}")


if __name__ == "__main__":
    main()
