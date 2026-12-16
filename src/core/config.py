"""Configuration via pydantic-settings — 12-factor.

Spec: docs/20-development-conventions.md (Configuration section).
Iron Rule 4: org_id middleware reads context from here.
Iron Rule 8: degraded-mode thresholds configurable here.
"""

from functools import lru_cache
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )

    # === Company research ===
    # Platform ceiling no org's research_budget_usd_month may exceed.
    RESEARCH_BUDGET_CEILING_USD: float = 500.0
    # How often the watch sweeps every watched company (operator config only).
    RESEARCH_WATCH_EVERY_HOURS: int = 6
    # SEC EDGAR asks every client to name itself with a real contact in the
    # User-Agent and blocks anonymous traffic. REQUIRED in production: set it to
    # the operator's name and a monitored email address; this default is a
    # placeholder for development only.
    SEC_EDGAR_USER_AGENT: str = "StaffMind research (ops@example.com)"
    # Exa web search — the deployment's own vendor account, used by EVERY org
    # whose StaffMind has research switched on. One key for the install, because Exa
    # is OUR supplier and not something a customer brings: see the
    # PLATFORM_OWNED note on its ConnectorSpec. An org that does bring its own
    # account still wins, via ORGCFG__<SLUG>__EXA__API_KEY.
    # Unset means no web search: runs finish honestly with
    # "Not connected, so not looked at: Exa."
    EXA_API_KEY: str = ""

    # === Application ===
    APP_NAME: str = "staffmind"
    APP_ENV: Literal["development", "staging", "production"] = "development"
    APP_LOG_LEVEL: str = "INFO"
    APP_HOST: str = "0.0.0.0"
    APP_PORT: int = 8700
    APP_CORS_ORIGINS: str = "http://localhost:8701"
    # Public base URL of the frontend — used in outbound links (password
    # reset). Falls back to the first CORS origin when unset.
    FRONTEND_BASE_URL: str = ""

    # === Database ===
    DATABASE_URL: str = Field(default=...)
    DATABASE_URL_SYNC: str = Field(default=...)
    DB_POOL_SIZE: int = 10
    DB_MAX_OVERFLOW: int = 5
    #: Lowered from 30 on 2026-12-09. The browser gives up at 15 seconds
    #: (`frontend/src/lib/api/client.ts`, API_TIMEOUT_MS), so a 30-second pool
    #: wait could only ever expire AFTER the client had stopped listening: on
    #: 2026-12-08 the exhausted-pool requests were abandoned mid-flight and
    #: wrote no status line at all, which is why the logs could not say what
    #: they returned. A wait that outlives the waiter is not patience, it is a
    #: blind spot. Ten seconds fails while someone is still there to be told.
    DB_POOL_TIMEOUT_SECONDS: int = 10

    # === Cache (Redis) ===
    # Host port standardised to 8711 (see docker-compose.yml).
    REDIS_URL: str = "redis://localhost:8711/0"
    REDIS_CACHE_TTL_SECONDS: int = 300

    # === NATS ===
    NATS_URL: str = "nats://localhost:8712"
    NATS_STREAM_NAME: str = "staffmind_events"
    # Optional explicit monitoring HTTP endpoint. Set in prod when NATS
    # runs externally on a non-default port; otherwise
    # health.py::_nats_monitoring_url derives from NATS_URL.
    NATS_MONITORING_URL: str = ""

    # === Meilisearch ===
    MEILI_HOST: str = "http://localhost:8714"
    MEILI_MASTER_KEY: str = "dev_master_key_change_me"

    # === Object storage (LEGACY MinIO/S3 — health-check only, unused by app
    # code; retained untouched per Document-capability Slice-0 MinIO Decision A).
    S3_ENDPOINT: str = "http://localhost:8715"
    S3_BUCKET: str = "staffmind-dev"
    S3_ACCESS_KEY: str = "pinacca"
    S3_SECRET_KEY: str = "dev_change_me"
    S3_REGION: str = "us-east-1"

    # === Document Management — storage provider switch ===
    # ONE explicit, self-documenting selector (12-factor: chosen per environment
    # via env, never hard-coded). Consumed by services.storage.factory.
    #   • memory  — in-memory fake; tests / zero-infra dev (no real blobs)
    #   • azurite — real Azure SDK against the local emulator (connection string)
    #   • azure   — real Azure via Entra managed/workload identity (NO keys)
    # Enterprise-grade posture: 'azure' carries NO secret — auth is managed
    # identity + short-lived user-delegation SAS. 'azurite' uses a connection
    # string (embeds a dev key) and is LOCAL ONLY. In prod, non-secret settings
    # come from platform config / Key Vault references, secrets from managed
    # identity — nothing sensitive lives in the image or repo.
    DOCUMENT_STORAGE_PROVIDER: Literal["memory", "azurite", "azure"] = "memory"
    AZURE_STORAGE_ACCOUNT_URL: str = ""  # e.g. https://acct.blob.core.windows.net
    AZURE_STORAGE_CONTAINER: str = "crm-documents"  # private container
    AZURE_STORAGE_CONNECTION_STRING: str = ""  # DEV/Azurite ONLY (embeds a key)
    # DEPRECATED back-compat flag (superseded by DOCUMENT_STORAGE_PROVIDER).
    # True → 'memory'; False → 'azurite' if a connection string is set, else
    # 'azure'. Honoured only when DOCUMENT_STORAGE_PROVIDER is left at default.
    AZURE_BLOB_DEV_MODE: bool = True
    # Upload/download authorizations are short-lived (never reusable/long-lived).
    DOCUMENT_UPLOAD_SAS_TTL_SECONDS: int = 900   # 15 min to complete an upload
    DOCUMENT_DOWNLOAD_SAS_TTL_SECONDS: int = 300  # 5 min read window
    DOCUMENT_MAX_SIZE_BYTES: int = 104857600      # 100 MiB
    # Comma-separated MIME allow-list override; empty ⇒ the code default list.
    DOCUMENT_ALLOWED_CONTENT_TYPES: str = ""
    # Malware scanning is DEFERRED this release (no approved scanner in-repo).
    # Never set True unless a real scanner drives SCANNING→READY/QUARANTINED.
    DOCUMENT_SCAN_ENABLED: bool = False
    # Abandoned PENDING_UPLOAD rows older than this are swept to FAILED.
    DOCUMENT_ABANDONED_UPLOAD_TTL_MINUTES: int = 120

    # === Auth ===
    JWT_SECRET_KEY: str = Field(default=...)
    JWT_ALGORITHM: str = "HS256"  # NOTE: ADR-0001 specifies RS256 for prod; HS256 acceptable for dev
    JWT_ACCESS_TOKEN_MINUTES: int = 15
    JWT_REFRESH_TOKEN_DAYS: int = 7

    # === Entra ID SSO (per docs/09-integrations/09.09) ===
    ENTRA_TENANT_ID: str = ""
    ENTRA_CLIENT_ID: str = ""
    ENTRA_CLIENT_SECRET: str = ""
    ENTRA_REDIRECT_URI: str = "http://localhost:8700/api/v1/auth/sso/callback"
    ENTRA_DEV_MOCK: bool = True  # Phase 0 dev convenience; flip to False in staging/prod
    # Independent of ENTRA_DEV_MOCK on purpose: this flag ONLY controls the
    # passwordless local-login convenience for seeded demo accounts (the
    # one-click sign-in buttons). ENTRA_DEV_MOCK ONLY controls whether
    # /auth/sso/start points at the synthetic dev-mock redirect vs a real
    # Microsoft authorize URL. Splitting them lets a developer test the
    # REAL Entra SSO flow (ENTRA_DEV_MOCK=false) while keeping the demo
    # buttons usable — before this existed, the two were the same switch,
    # so testing real SSO always broke every seeded demo login. Same
    # production hard-fail treatment as ENTRA_DEV_MOCK below.
    DEV_ALLOW_PASSWORDLESS_LOGIN: bool = True

    # === LLM provider (per ADR-0004; multi-provider per ADR-010) ===
    #   claude          — the direct Anthropic adapter (default; unchanged)
    #   openai_compat   — ANY OpenAI-compatible endpoint: a LiteLLM proxy,
    #                     OpenRouter, Azure OpenAI, Groq, vLLM, Ollama …
    #                     (ADR-010: breadth comes from the endpoint, not from
    #                     importing a provider SDK into the pinned stack)
    #   mock            — deterministic, key-free; dev/CI only, blocked in prod
    LLM_PROVIDER: Literal[
        "claude", "openai_compat", "copilot", "gemini", "self_hosted", "mock"
    ] = "mock"
    ANTHROPIC_API_KEY: str = ""

    # --- OpenAI-compatible gateway (ADR-010) ---
    #: Base URL INCLUDING the version segment, e.g. "https://gw.internal/v1".
    LLM_GATEWAY_BASE_URL: str = ""
    LLM_GATEWAY_API_KEY: str = ""
    #: Model used when no per-agent/class route matches.
    LLM_GATEWAY_MODEL: str = "gpt-4o-mini"
    LLM_GATEWAY_EMBEDDING_MODEL: str = "text-embedding-3-small"
    LLM_GATEWAY_TIMEOUT_S: float = 90.0
    #: Per-agent / per-class model routing (ADR-010 §4). Comma-separated
    #: "key=model" pairs where key is an agent id (AGT-05) or a class
    #: (extraction | narration | reasoning). Malformed entries are ignored,
    #: never fatal — see services/llm_routing.parse_routes.
    #: e.g. "extraction=gpt-4o-mini,reasoning=gpt-4o,AGT-RC=claude-3-5-sonnet"
    LLM_MODEL_ROUTES: str = ""
    # ADR-009 cutover flag. When True (the default since parity was proven —
    # scripted parity suite + real-MAF validation), Ask StaffMind serves a turn
    # through the governed AgentRuntime tool-use loop. Set False to instantly
    # roll back to the retained legacy plan→retrieve→compose pipeline (both
    # paths reuse the same laws: citation validation, honest-empty, engine-only
    # writes, audit). This flag IS the rollback control — keep the legacy path
    # until the runtime has proven itself in production.
    STAFFMIND_RUNTIME_ENABLED: bool = True
    COPILOT_API_KEY: str = ""
    GEMINI_API_KEY: str = ""

    # === Stale SLAs (NFR-11 configurable) ===
    STALE_LEAD_SLA_DAYS: int = 7
    STALE_STAGE_SLA_DAYS_QUALIFYING: int = 14
    STALE_STAGE_SLA_DAYS_DEVELOPING: int = 21
    STALE_STAGE_SLA_DAYS_PROPOSING: int = 21
    STALE_STAGE_SLA_DAYS_CLOSING: int = 30

    # === Microsoft Graph (Teams + Outlook email) — H-1 / H-3 ===
    GRAPH_TENANT_ID: str = ""
    GRAPH_CLIENT_ID: str = ""
    GRAPH_CLIENT_SECRET: str = ""
    GRAPH_DEV_MOCK: bool = True  # off in staging/prod
    #: Send customer email through Graph AS THE SALESPERSON rather than through
    #: an SMTP relay as no-reply@ (2026-08-06). Deliberately a separate opt-in
    #: from the GRAPH_* credentials above: those already exist for Teams, and
    #: a tenant that has consented to Teams scopes has NOT necessarily granted
    #: Mail.Send — flipping to Graph mail on the mere presence of credentials
    #: would break every customer send with a 403. Requires Mail.Send
    #: (application) + admin consent, scoped by an Application Access Policy.
    GRAPH_MAIL_ENABLED: bool = False
    # The Team that hosts StaffMind opportunity channels. Each org maps to one Team.
    GRAPH_OPPORTUNITY_TEAM_ID: str = ""

    # === SMTP fallback email — H-3 ===
    # ── Outbound email: provider selection (port + adapter) ─────────────
    #: Which transport sends mail. One of: acs | graph | smtp | resend.
    #: ACS is the Pinacca standard; SMTP is for on-prem/customer relays and
    #: has a hard expiry against Exchange Online (Basic auth retires end of
    #: December 2026). Changing this needs NO code change anywhere.
    EMAIL_PROVIDER: str = "smtp"
    #: The From address. ACS requires this to be a sender on its verified
    #: domain — anything else is a 403 at the service.
    EMAIL_SENDER: str = ""
    #: ACS credential. Environment / Key Vault only: never the database, never
    #: an API response, never editable in the admin UI.
    AZURE_COMMUNICATION_CONNECTION_STRING: str = ""
    #: Master switch. When false, every send logs its intent and returns
    #: success without touching a provider.
    EMAIL_ENABLED: bool = True
    #: Retries for TRANSIENT failures only; the adapter classifies.
    EMAIL_MAX_RETRIES: int = 2

    SMTP_HOST: str = ""
    SMTP_PORT: int = 587
    SMTP_USERNAME: str = ""
    SMTP_PASSWORD: str = ""
    SMTP_FROM_ADDRESS: str = "no-reply@pinacca.com"
    SMTP_DEV_MOCK: bool = True
    #: ── EMAIL TEST MODE — the guardrail for environments holding REAL data ──
    #: ON BY DEFAULT, deliberately: this database is loaded with live customer
    #: contacts migrated from Dynamics, and a correctly-configured relay is the
    #: only thing standing between a dev run and mail landing in a customer's
    #: inbox. A default of False would make "safe" the thing you have to
    #: remember, which is not a control at all.
    #:
    #: While true, EVERY outbound message — To, CC and BCC alike — is delivered
    #: only to EMAIL_TEST_RECIPIENTS, the subject is prefixed "[LOCAL TEST]",
    #: and the intended recipients survive as X-Original-To/Cc/Bcc headers, a
    #: body banner, the audit row and the logs (metadata, never delivery).
    #:
    #: Production: set EMAIL_TEST_MODE=false and delivery returns to the real
    #: recipients with no code change. Leaving it TRUE in production is a
    #: misconfiguration that would silently withhold customer mail, so a send
    #: refuses loudly rather than quietly diverting it.
    EMAIL_TEST_MODE: bool = True
    #: Comma-separated allow-list. Test mode delivers to these and nothing else.
    #: If this is EMPTY while test mode is on, sends are REFUSED — never
    #: "fall back to the real recipient", which would defeat the entire point.
    EMAIL_TEST_RECIPIENTS: str = (
        "skoonisetty@pinacca.com,nnarasimhaiah@pinacca.com"
    )
    #: Legacy single-address form (2026-08-05). Still honoured — folded into
    #: EMAIL_TEST_RECIPIENTS — so an existing .env keeps working.
    EMAIL_TEST_REDIRECT_TO: str = ""

    @property
    def email_test_recipients_list(self) -> list[str]:
        """The approved test mailboxes, de-duplicated, order preserved."""
        raw = f"{self.EMAIL_TEST_RECIPIENTS},{self.EMAIL_TEST_REDIRECT_TO}"
        seen: dict[str, None] = {}
        for part in raw.split(","):
            addr = part.strip()
            if addr:
                seen.setdefault(addr, None)
        return list(seen)

    # === Email-inbound (leads-from-email) — H-2 ===
    # Shared-secret header used by the SMTP gateway / webhook forwarder so
    # that arbitrary callers cannot inject leads. In prod, this is a 32-byte
    # secret in Vault and rotated.
    EMAIL_INBOUND_SHARED_SECRET: str = ""

    # === Circuit-breaker thresholds (Iron Rule 8) ===
    CIRCUIT_BREAKER_FAILURE_THRESHOLD: int = 5
    CIRCUIT_BREAKER_RECOVERY_SECONDS: int = 60

    # === Dynamics 365 OData connector — P0-M-5 closure ===
    DYNAMICS_TENANT_ID: str = ""
    DYNAMICS_CLIENT_ID: str = ""
    DYNAMICS_CLIENT_SECRET: str = ""
    DYNAMICS_BASE_URL: str = ""  # e.g. https://orgXXXX.crm.dynamics.com
    DYNAMICS_DEV_MOCK: bool = True
    #: A pre-minted DELEGATED bearer token for Dataverse, used INSTEAD of the
    #: client-credentials flow when set (2026-08-20).
    #:
    #: Why this exists: Dataverse rejects a service principal until an
    #: Application User record is created for it in the target environment
    #: (0x80072560, "the user is not a member of the organization"), which needs
    #: a Power Platform admin. A human who already has Dynamics access does not
    #: need that record — they ARE a member — so a one-time migration can run
    #: under their identity while the app registration is still being set up.
    #:
    #: Deliberately NOT a stored credential: mint it per run
    #: (`az account get-access-token --resource <DYNAMICS_BASE_URL>`) and pass it
    #: to that process only. It expires in about an hour, which is the point —
    #: nothing long-lived is written to .env, and there is no HTTP endpoint that
    #: accepts a token (that would make this app a credential forwarder).
    DYNAMICS_ACCESS_TOKEN: str = ""

    # === Teams bot — P2a-F6 ===
    GRAPH_TEAMS_BOT_APP_ID: str = ""
    GRAPH_TEAMS_BOT_APP_SECRET: str = ""
    # Shared-secret used by the bot's webhook → StaffMind, rotated quarterly.
    GRAPH_TEAMS_BOT_WEBHOOK_SECRET: str = ""

    # === Meeting recording webhook (P2b-1) ===
    GRAPH_MEETING_WEBHOOK_SECRET: str = ""
    # Recording provider preference order: "teams_native,fireflies,notion"
    RECORDING_PROVIDER_ORDER: str = "teams_native,fireflies,notion"

    # === Fireflies + Notion recording providers (P2b-5) ===
    FIREFLIES_API_KEY: str = ""
    FIREFLIES_DEV_MOCK: bool = True
    NOTION_API_KEY: str = ""
    NOTION_DEV_MOCK: bool = True

    # === Phase 4 — Delivery PMO MIS (BoB integration) ===
    DELIVERY_PMO_BASE_URL: str = ""
    DELIVERY_PMO_API_TOKEN: str = ""
    DELIVERY_PMO_DEV_MOCK: bool = True

    # === Phase 4 — Claim integration ===
    CLAIM_BASE_URL: str = ""
    CLAIM_API_TOKEN: str = ""
    CLAIM_WEBHOOK_SECRET: str = ""
    CLAIM_DEV_MOCK: bool = True

    # Ledger 4 — Delivery/PMO actuals feed (realized revenue back-flow).
    PMO_ACTUALS_WEBHOOK_SECRET: str = ""

    # Public lead capture (website forms / marketing automation → Leads).
    LEAD_CAPTURE_WEBHOOK_SECRET: str = ""

    # === Phase 4 — FX rate provider ===
    FX_BASE_CURRENCY: str = "USD"
    FX_PROVIDER: str = "mock"        # "mock" | "openexchangerates" | "ecb"
    FX_API_KEY: str = ""
    FX_DEV_MOCK: bool = True

    # === Promise flag default (D-03 OPEN) ===
    PROMISE_FLAG_DEFAULT: bool = False

    @model_validator(mode="after")
    def _enforce_production_safety(self) -> "Settings":
        """Fail-fast guard for APP_ENV=production. Inert in dev/staging.

        HARD failures (refuse to boot) — security + data-integrity criticals:
          • ENTRA_DEV_MOCK on  → auth bypass (any password accepted)
          • DEV_ALLOW_PASSWORDLESS_LOGIN on → same bypass, decoupled switch
          • LLM_PROVIDER=mock   → fabricated AI output
          • dev-default secrets unrotated (MEILI / S3)
          • Entra creds missing while SSO is enabled
          • JWT secret too short

        SOFT warnings (logged, non-blocking) — the other integration mocks.
        Which integrations are live can be a phased decision, so we surface
        them loudly rather than block boot.
        """
        if self.APP_ENV != "production":
            return self

        problems: list[str] = []

        if self.ENTRA_DEV_MOCK:
            problems.append("ENTRA_DEV_MOCK must be false (auth bypass otherwise)")
        else:
            for name in ("ENTRA_TENANT_ID", "ENTRA_CLIENT_ID", "ENTRA_CLIENT_SECRET"):
                if not getattr(self, name):
                    problems.append(f"{name} is required when ENTRA_DEV_MOCK=false")

        if self.DEV_ALLOW_PASSWORDLESS_LOGIN:
            problems.append(
                "DEV_ALLOW_PASSWORDLESS_LOGIN must be false (auth bypass otherwise)"
            )

        if self.LLM_PROVIDER == "mock":
            problems.append("LLM_PROVIDER must not be 'mock' in production")
        elif self.LLM_PROVIDER not in ("claude", "openai_compat"):
            # The remaining Literal values are roadmap placeholders with no
            # adapter behind them. Booting with one would pass config but
            # crash at the first agent call — fail fast instead.
            problems.append(
                f"LLM_PROVIDER={self.LLM_PROVIDER!r} has no implemented adapter "
                "and no implemented agent runtime — set 'claude', "
                "'openai_compat', or 'mock'"
            )
        if self.LLM_PROVIDER == "claude" and not self.ANTHROPIC_API_KEY:
            # A real model provider with no key degrades EVERY request (Iron
            # Rule 8) — in production that is a misconfiguration, not a mode.
            problems.append(
                "ANTHROPIC_API_KEY is required when LLM_PROVIDER=claude"
            )
        if self.LLM_PROVIDER == "openai_compat":
            for name in ("LLM_GATEWAY_BASE_URL", "LLM_GATEWAY_API_KEY"):
                if not getattr(self, name):
                    problems.append(
                        f"{name} is required when LLM_PROVIDER=openai_compat"
                    )
            if not self.ANTHROPIC_API_KEY:
                # ADR-010 scopes Layer 2 (the MAF tool-use runtime) OUT of the
                # multi-provider work: Ask StaffMind and the Analyst still run on
                # Anthropic. Booting without that key would serve 16 agents
                # happily and then hard-fail the moment someone asks StaffMind a
                # question — refuse now, with the reason, instead.
                problems.append(
                    "ANTHROPIC_API_KEY is still required when "
                    "LLM_PROVIDER=openai_compat — Ask StaffMind and the Analyst "
                    "run on the MAF agent runtime (ADR-010 defers Layer 2)"
                )

        if self.MEILI_MASTER_KEY == "dev_master_key_change_me":
            problems.append("MEILI_MASTER_KEY is still the dev default — rotate it")
        if self.S3_SECRET_KEY == "dev_change_me":
            problems.append("S3_SECRET_KEY is still the dev default — rotate it")

        if len(self.JWT_SECRET_KEY) < 32:
            problems.append("JWT_SECRET_KEY must be at least 32 chars in production")

        if problems:
            raise ValueError(
                "Refusing to start in production with unsafe configuration:\n  - "
                + "\n  - ".join(problems)
            )

        # Soft warnings — integrations still mocked in prod (fake data).
        soft = {
            "GRAPH_DEV_MOCK": self.GRAPH_DEV_MOCK,
            "SMTP_DEV_MOCK": self.SMTP_DEV_MOCK,
            "DYNAMICS_DEV_MOCK": self.DYNAMICS_DEV_MOCK,
            "FIREFLIES_DEV_MOCK": self.FIREFLIES_DEV_MOCK,
            "NOTION_DEV_MOCK": self.NOTION_DEV_MOCK,
            "DELIVERY_PMO_DEV_MOCK": self.DELIVERY_PMO_DEV_MOCK,
            "CLAIM_DEV_MOCK": self.CLAIM_DEV_MOCK,
            "FX_DEV_MOCK": self.FX_DEV_MOCK,
            # Non-'azure' document storage in prod = fake/dev blobs (data loss
            # risk / a dev key). Surfaced loudly; documents may be phased.
            "DOCUMENT_STORAGE_PROVIDER=" + self.resolved_document_provider:
                self.resolved_document_provider != "azure",
        }
        still_mocked = [k for k, on in soft.items() if on]
        if still_mocked:
            import logging
            logging.getLogger("pinacca.config").warning(
                "Production starting with mocked integrations (these return fake "
                "data — enable + supply credentials before relying on them): %s",
                ", ".join(still_mocked),
            )
        return self

    @property
    def resolved_document_provider(self) -> str:
        """The effective document storage provider: the explicit
        DOCUMENT_STORAGE_PROVIDER wins; if left at the 'memory' default the
        deprecated AZURE_BLOB_DEV_MODE flag is honoured for back-compat."""
        if self.DOCUMENT_STORAGE_PROVIDER != "memory":
            return self.DOCUMENT_STORAGE_PROVIDER
        if not self.AZURE_BLOB_DEV_MODE:  # old-style: dev mode off → real storage
            return "azurite" if self.AZURE_STORAGE_CONNECTION_STRING else "azure"
        return "memory"

    @property
    def is_production(self) -> bool:
        return self.APP_ENV == "production"

    @property
    def cors_origins_list(self) -> list[str]:
        return [o.strip() for o in self.APP_CORS_ORIGINS.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
