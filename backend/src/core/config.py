
from functools import lru_cache
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", "backend/.env"),
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )

    RESEARCH_BUDGET_CEILING_USD: float = 500.0
    RESEARCH_WATCH_EVERY_HOURS: int = 6
    SEC_EDGAR_USER_AGENT: str = "StaffMind research (ops@example.com)"
    EXA_API_KEY: str = ""

    APP_NAME: str = "staffmind"
    APP_ENV: Literal["development", "staging", "production"] = "development"
    APP_LOG_LEVEL: str = "INFO"
    APP_HOST: str = "0.0.0.0"
    APP_PORT: int = 8700
    APP_CORS_ORIGINS: str = "http://localhost:8701"
    FRONTEND_BASE_URL: str = ""

    DATABASE_URL: str = Field(default=...)
    DATABASE_URL_SYNC: str = Field(default=...)
    DB_POOL_SIZE: int = 10
    DB_MAX_OVERFLOW: int = 5
    DB_POOL_TIMEOUT_SECONDS: int = 10

    REDIS_URL: str = "redis://localhost:8711/0"
    REDIS_CACHE_TTL_SECONDS: int = 300

    NATS_URL: str = "nats://localhost:8712"
    NATS_STREAM_NAME: str = "staffmind_events"
    NATS_MONITORING_URL: str = ""

    MEILI_HOST: str = "http://localhost:8714"
    MEILI_MASTER_KEY: str = "dev_master_key_change_me"

    S3_ENDPOINT: str = "http://localhost:8715"
    S3_BUCKET: str = "staffmind-dev"
    S3_ACCESS_KEY: str = "pinacca"
    S3_SECRET_KEY: str = "dev_change_me"
    S3_REGION: str = "us-east-1"

    DOCUMENT_STORAGE_PROVIDER: Literal["memory", "azurite", "azure"] = "memory"
    AZURE_STORAGE_ACCOUNT_URL: str = ""
    AZURE_STORAGE_CONTAINER: str = "crm-documents"
    AZURE_STORAGE_CONNECTION_STRING: str = ""
    AZURE_BLOB_DEV_MODE: bool = True
    DOCUMENT_UPLOAD_SAS_TTL_SECONDS: int = 900
    DOCUMENT_DOWNLOAD_SAS_TTL_SECONDS: int = 300
    DOCUMENT_MAX_SIZE_BYTES: int = 104857600
    DOCUMENT_ALLOWED_CONTENT_TYPES: str = ""
    DOCUMENT_SCAN_ENABLED: bool = False
    DOCUMENT_ABANDONED_UPLOAD_TTL_MINUTES: int = 120

    JWT_SECRET_KEY: str = Field(default=...)
    JWT_ALGORITHM: str = "HS256"
    JWT_ACCESS_TOKEN_MINUTES: int = 15
    JWT_REFRESH_TOKEN_DAYS: int = 7

    ENTRA_TENANT_ID: str = ""
    ENTRA_CLIENT_ID: str = ""
    ENTRA_CLIENT_SECRET: str = ""
    ENTRA_REDIRECT_URI: str = "http://localhost:8700/api/v1/auth/sso/callback"
    ENTRA_DEV_MOCK: bool = True
    DEV_ALLOW_PASSWORDLESS_LOGIN: bool = True

    LLM_PROVIDER: Literal[
        "claude", "openai_compat", "copilot", "gemini", "self_hosted", "mock"
    ] = "mock"
    ANTHROPIC_API_KEY: str = ""

    LLM_GATEWAY_BASE_URL: str = ""
    LLM_GATEWAY_API_KEY: str = ""
    LLM_GATEWAY_MODEL: str = "gpt-4o-mini"
    LLM_GATEWAY_EMBEDDING_MODEL: str = "text-embedding-3-small"
    LLM_GATEWAY_TIMEOUT_S: float = 90.0
    LLM_MODEL_ROUTES: str = ""
    STAFFMIND_RUNTIME_ENABLED: bool = True
    COPILOT_API_KEY: str = ""
    GEMINI_API_KEY: str = ""

    STALE_LEAD_SLA_DAYS: int = 7
    STALE_STAGE_SLA_DAYS_QUALIFYING: int = 14
    STALE_STAGE_SLA_DAYS_DEVELOPING: int = 21
    STALE_STAGE_SLA_DAYS_PROPOSING: int = 21
    STALE_STAGE_SLA_DAYS_CLOSING: int = 30

    GRAPH_TENANT_ID: str = ""
    GRAPH_CLIENT_ID: str = ""
    GRAPH_CLIENT_SECRET: str = ""
    GRAPH_DEV_MOCK: bool = True
    GRAPH_MAIL_ENABLED: bool = False
    GRAPH_OPPORTUNITY_TEAM_ID: str = ""

    EMAIL_PROVIDER: str = "smtp"
    EMAIL_SENDER: str = ""
    AZURE_COMMUNICATION_CONNECTION_STRING: str = ""
    EMAIL_ENABLED: bool = True
    EMAIL_MAX_RETRIES: int = 2

    SMTP_HOST: str = ""
    SMTP_PORT: int = 587
    SMTP_USERNAME: str = ""
    SMTP_PASSWORD: str = ""
    SMTP_FROM_ADDRESS: str = "no-reply@pinacca.com"
    SMTP_DEV_MOCK: bool = True
    EMAIL_TEST_MODE: bool = True
    EMAIL_TEST_RECIPIENTS: str = (
        "skoonisetty@pinacca.com,nnarasimhaiah@pinacca.com"
    )
    EMAIL_TEST_REDIRECT_TO: str = ""

    @property
    def email_test_recipients_list(self) -> list[str]:
        raw = f"{self.EMAIL_TEST_RECIPIENTS},{self.EMAIL_TEST_REDIRECT_TO}"
        seen: dict[str, None] = {}
        for part in raw.split(","):
            addr = part.strip()
            if addr:
                seen.setdefault(addr, None)
        return list(seen)

    EMAIL_INBOUND_SHARED_SECRET: str = ""

    CIRCUIT_BREAKER_FAILURE_THRESHOLD: int = 5
    CIRCUIT_BREAKER_RECOVERY_SECONDS: int = 60

    DYNAMICS_TENANT_ID: str = ""
    DYNAMICS_CLIENT_ID: str = ""
    DYNAMICS_CLIENT_SECRET: str = ""
    DYNAMICS_BASE_URL: str = ""
    DYNAMICS_DEV_MOCK: bool = True
    DYNAMICS_ACCESS_TOKEN: str = ""

    GRAPH_TEAMS_BOT_APP_ID: str = ""
    GRAPH_TEAMS_BOT_APP_SECRET: str = ""
    GRAPH_TEAMS_BOT_WEBHOOK_SECRET: str = ""

    GRAPH_MEETING_WEBHOOK_SECRET: str = ""
    RECORDING_PROVIDER_ORDER: str = "teams_native,fireflies,notion"

    FIREFLIES_API_KEY: str = ""
    FIREFLIES_DEV_MOCK: bool = True
    NOTION_API_KEY: str = ""
    NOTION_DEV_MOCK: bool = True

    DELIVERY_PMO_BASE_URL: str = ""
    DELIVERY_PMO_API_TOKEN: str = ""
    DELIVERY_PMO_DEV_MOCK: bool = True

    CLAIM_BASE_URL: str = ""
    CLAIM_API_TOKEN: str = ""
    CLAIM_WEBHOOK_SECRET: str = ""
    CLAIM_DEV_MOCK: bool = True

    PMO_ACTUALS_WEBHOOK_SECRET: str = ""

    LEAD_CAPTURE_WEBHOOK_SECRET: str = ""

    FX_BASE_CURRENCY: str = "USD"
    FX_PROVIDER: str = "mock"
    FX_API_KEY: str = ""
    FX_DEV_MOCK: bool = True

    PROMISE_FLAG_DEFAULT: bool = False

    @model_validator(mode="after")
    def _enforce_production_safety(self) -> "Settings":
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
            problems.append(
                f"LLM_PROVIDER={self.LLM_PROVIDER!r} has no implemented adapter "
                "and no implemented agent runtime — set 'claude', "
                "'openai_compat', or 'mock'"
            )
        if self.LLM_PROVIDER == "claude" and not self.ANTHROPIC_API_KEY:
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

        soft = {
            "GRAPH_DEV_MOCK": self.GRAPH_DEV_MOCK,
            "SMTP_DEV_MOCK": self.SMTP_DEV_MOCK,
            "DYNAMICS_DEV_MOCK": self.DYNAMICS_DEV_MOCK,
            "FIREFLIES_DEV_MOCK": self.FIREFLIES_DEV_MOCK,
            "NOTION_DEV_MOCK": self.NOTION_DEV_MOCK,
            "DELIVERY_PMO_DEV_MOCK": self.DELIVERY_PMO_DEV_MOCK,
            "CLAIM_DEV_MOCK": self.CLAIM_DEV_MOCK,
            "FX_DEV_MOCK": self.FX_DEV_MOCK,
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
        if self.DOCUMENT_STORAGE_PROVIDER != "memory":
            return self.DOCUMENT_STORAGE_PROVIDER
        if not self.AZURE_BLOB_DEV_MODE:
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
