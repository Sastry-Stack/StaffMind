"""Per-org AI model configuration — ADR-010 Phase 2.

Owns the `llm_configs` row for the caller's org and enforces two rules that
matter more than the feature itself:

  1. **The key never comes back out.** It is encrypted with the shared
     `secret_box` (rule 12 — one canonical secret path) and every read hands
     out a mask. A settings screen that echoes an API key is a credential leak
     with a nice font.
  2. **Only administrators may change which model runs the business**, and
     every change is audited — with the key redacted from the audit too.

Absent row = "inherit the platform default". An org that never opens the
screen behaves exactly as it did before this table existed.
"""

# SCOPE-EXEMPT (region layer only):
#   one LLM config row per org; provider configuration is not regional.
# The ORG predicate is NOT exempt and is linted separately — see
# scripts/tenancy_allowlist.py for why the two axes are kept apart.

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import structlog
from sqlalchemy import select

from src.core.exceptions import PermissionDenied, Validation
from src.core.secret_box import decrypt_str, encrypt_str
from src.models.llm_config import LlmConfig
from src.services.base import TenantScopedService
from src.services.llm_routing import ROUTE_CLASSES, SUPPORTED_MODELS

log = structlog.get_logger(__name__)

#: Who may see or change AI configuration. Deliberately tighter than
#: LEADERSHIP_ROLES — an exec reads the numbers, an admin runs the platform.
ADMIN_ROLES: frozenset[str] = frozenset({"org_admin", "super_admin"})

PROVIDER_KINDS: frozenset[str] = frozenset({"default", "claude", "openai_compat"})

_VALID_MODEL_IDS: frozenset[str] = frozenset(m["id"] for m in SUPPORTED_MODELS)
_VALID_ROUTE_KEYS: frozenset[str] = frozenset(
    [c["key"] for c in ROUTE_CLASSES]
) | frozenset()  # agent ids are also allowed; validated below


def mask_key(plaintext: str) -> str:
    """`sk-super-secret-1234` → `sk-s…1234`. Empty stays empty.

    Enough for an admin to recognise which key is installed, useless to
    anyone who intercepts it.
    """
    if not plaintext:
        return ""
    if len(plaintext) <= 8:
        return "…" + plaintext[-2:]
    return f"{plaintext[:4]}…{plaintext[-4:]}"


class LlmConfigService(TenantScopedService):
    """Read/write the org's AI model configuration."""

    # ── authority ───────────────────────────────────────────────────────────

    def _require_admin(self, verb: str) -> None:
        if self.actor.role not in ADMIN_ROLES:
            raise PermissionDenied(
                f"Only an organisation administrator may {verb} AI configuration."
            )

    # ── read ────────────────────────────────────────────────────────────────

    async def _row(self) -> LlmConfig | None:
        return (
            await self.session.execute(
                select(LlmConfig).where(LlmConfig.org_id == self.org_id)
            )
        ).scalar_one_or_none()

    async def get(self) -> dict[str, Any]:
        """The configuration as the screen should see it — masked, never raw."""
        self._require_admin("view")
        row = await self._row()
        if row is None:
            return {
                "provider_kind": "default",
                "base_url": "",
                "api_key_masked": "",
                "default_model": "",
                "embedding_model": "",
                "routes": {},
                "enabled": False,
                "last_test_at": None,
                "last_test_ok": None,
                "last_test_message": "",
            }
        return {
            "provider_kind": row.provider_kind,
            "base_url": row.base_url,
            # NOTE: the field is called *_masked on purpose. There is no code
            # path that returns the plaintext to a caller outside this service.
            "api_key_masked": mask_key(decrypt_str(row.api_key_encrypted)),
            "default_model": row.default_model,
            "embedding_model": row.embedding_model,
            "routes": dict(row.routes or {}),
            "enabled": row.enabled,
            "last_test_at": row.last_test_at.isoformat() if row.last_test_at else None,
            "last_test_ok": row.last_test_ok,
            "last_test_message": row.last_test_message,
        }

    async def resolved_api_key(self) -> str:
        """Plaintext key for INTERNAL use (the resolver / a connection test).
        Never call this from a router."""
        row = await self._row()
        return decrypt_str(row.api_key_encrypted) if row else ""

    # ── write ───────────────────────────────────────────────────────────────

    def _validate(self, provider_kind: str, default_model: str,
                  routes: dict[str, str] | None) -> None:
        if provider_kind not in PROVIDER_KINDS:
            raise Validation(f"Unknown provider {provider_kind!r}.")
        if default_model and default_model not in _VALID_MODEL_IDS:
            # Curated list, not free text — see SUPPORTED_MODELS for why.
            raise Validation(
                f"Model {default_model!r} is not on the supported list."
            )
        for key, model in (routes or {}).items():
            if model not in _VALID_MODEL_IDS:
                raise Validation(f"Model {model!r} is not on the supported list.")
            if not key or len(key) > 40:
                raise Validation(f"Invalid routing key {key!r}.")

    async def save(
        self,
        *,
        provider_kind: str,
        base_url: str = "",
        api_key: str | None = None,
        default_model: str = "",
        embedding_model: str = "",
        routes: dict[str, str] | None = None,
        enabled: bool | None = None,
    ) -> dict[str, Any]:
        """Create or update this org's configuration.

        `api_key=None` means *leave the stored key alone* — so an admin can
        change a model without re-typing the secret. Pass `""` to clear it.
        """
        self._require_admin("change")
        self._validate(provider_kind, default_model, routes)

        row = await self._row()
        created = row is None
        if row is None:
            row = LlmConfig(org_id=self.org_id)
            self.session.add(row)

        row.provider_kind = provider_kind
        row.base_url = (base_url or "").strip()
        row.default_model = default_model or ""
        row.embedding_model = embedding_model or ""
        row.routes = dict(routes or {})
        if enabled is not None:
            row.enabled = bool(enabled)
        if api_key is not None:
            row.api_key_encrypted = encrypt_str(api_key)
            # A new credential invalidates the previous test result — showing
            # a stale green tick against a changed key would be a lie.
            row.last_test_ok = None
            row.last_test_at = None
            row.last_test_message = ""
        await self.session.flush()

        await self.write_audit(
            action="llm_config.saved",
            entity_type="llm_configs",
            entity_id=row.id,
            context={
                "created": created,
                "provider_kind": row.provider_kind,
                "base_url": row.base_url,
                "default_model": row.default_model,
                "routes": row.routes,
                "enabled": row.enabled,
                # The key is NEVER recorded — only whether it changed.
                "api_key_changed": api_key is not None,
            },
        )
        return await self.get()

    # ── test connection ─────────────────────────────────────────────────────

    async def test_connection(self) -> dict[str, Any]:
        """Actually call the configured endpoint and report the truth.

        Never raises: a failed test is a RESULT the screen renders, not an
        exception the admin has to decode from a stack trace.
        """
        self._require_admin("test")
        row = await self._row()
        if row is None or row.provider_kind != "openai_compat":
            return {"ok": False,
                    "message": "Nothing to test — no gateway is configured."}

        from src.integrations.llm.base import LLMMessage
        from src.integrations.llm.openai_compat_adapter import OpenAICompatLLMClient

        client: Any = OpenAICompatLLMClient(
            base_url=row.base_url,
            api_key=decrypt_str(row.api_key_encrypted),
            model=row.default_model or "gpt-4o-mini",
            timeout_s=20.0,
        )
        ok, message = True, ""
        try:
            resp = await client.complete(
                system="Reply with the single word: ok",
                messages=[LLMMessage(role="user", content="ping")],
                max_tokens=8,
                temperature=0.0,
            )
            message = (
                f"Connected — {resp.model} replied in {resp.latency_ms}ms."
            )
        except Exception as exc:  # DegradedMode and anything unforeseen
            ok = False
            message = str(exc)[:400]

        row.last_test_ok = ok
        row.last_test_at = datetime.now(UTC)
        row.last_test_message = message
        await self.session.flush()
        await self.write_audit(
            action="llm_config.tested",
            entity_type="llm_configs",
            entity_id=row.id,
            context={"ok": ok, "message": message},
        )
        return {"ok": ok, "message": message}

    # ── catalog for the screen ──────────────────────────────────────────────

    @staticmethod
    def catalog() -> dict[str, Any]:
        """What the UI is allowed to offer. Curated on purpose."""
        return {"models": SUPPORTED_MODELS, "classes": ROUTE_CLASSES}


async def load_org_llm_settings(session, org_id: uuid.UUID) -> dict[str, Any] | None:
    """Internal, unscoped read used by the resolver on the hot path.

    Returns None when the org has no enabled configuration, which means
    "use the platform default" — the pre-Phase-2 behaviour.
    """
    row = (
        await session.execute(select(LlmConfig).where(LlmConfig.org_id == org_id))
    ).scalar_one_or_none()
    if row is None or not row.enabled or row.provider_kind == "default":
        return None
    return {
        "provider_kind": row.provider_kind,
        "base_url": row.base_url,
        "api_key": decrypt_str(row.api_key_encrypted),
        "default_model": row.default_model,
        "embedding_model": row.embedding_model,
        "routes": dict(row.routes or {}),
    }
