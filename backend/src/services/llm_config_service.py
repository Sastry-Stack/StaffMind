# SCOPE-EXEMPT: region layer is not applied to this table by design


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

ADMIN_ROLES: frozenset[str] = frozenset({"org_admin", "super_admin"})

PROVIDER_KINDS: frozenset[str] = frozenset({"default", "claude", "openai_compat"})

_VALID_MODEL_IDS: frozenset[str] = frozenset(m["id"] for m in SUPPORTED_MODELS)
_VALID_ROUTE_KEYS: frozenset[str] = frozenset(
    [c["key"] for c in ROUTE_CLASSES]
) | frozenset()


def mask_key(plaintext: str) -> str:
    if not plaintext:
        return ""
    if len(plaintext) <= 8:
        return "…" + plaintext[-2:]
    return f"{plaintext[:4]}…{plaintext[-4:]}"


class LlmConfigService(TenantScopedService):


    def _require_admin(self, verb: str) -> None:
        if self.actor.role not in ADMIN_ROLES:
            raise PermissionDenied(
                f"Only an organisation administrator may {verb} AI configuration."
            )


    async def _row(self) -> LlmConfig | None:
        return (
            await self.session.execute(
                select(LlmConfig).where(LlmConfig.org_id == self.org_id)
            )
        ).scalar_one_or_none()

    async def get(self) -> dict[str, Any]:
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
        row = await self._row()
        return decrypt_str(row.api_key_encrypted) if row else ""


    def _validate(self, provider_kind: str, default_model: str,
                  routes: dict[str, str] | None) -> None:
        if provider_kind not in PROVIDER_KINDS:
            raise Validation(f"Unknown provider {provider_kind!r}.")
        if default_model and default_model not in _VALID_MODEL_IDS:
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
                "api_key_changed": api_key is not None,
            },
        )
        return await self.get()


    async def test_connection(self) -> dict[str, Any]:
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
        except Exception as exc:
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


    @staticmethod
    def catalog() -> dict[str, Any]:
        return {"models": SUPPORTED_MODELS, "classes": ROUTE_CLASSES}


async def load_org_llm_settings(session, org_id: uuid.UUID) -> dict[str, Any] | None:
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
