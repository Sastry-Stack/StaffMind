
from __future__ import annotations

import pytest

from src.core.config import Settings


def _prod(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = dict(
        APP_ENV="production",
        ENTRA_DEV_MOCK=False,
        DEV_ALLOW_PASSWORDLESS_LOGIN=False,
        ENTRA_TENANT_ID="tenant",
        ENTRA_CLIENT_ID="client",
        ENTRA_CLIENT_SECRET="secret",  # noqa: S106 — test fixture, not a real secret
        MEILI_MASTER_KEY="rotated-master-key",
        S3_SECRET_KEY="rotated-s3-secret",  # noqa: S106 — test fixture
        JWT_SECRET_KEY="x" * 40,
        LLM_PROVIDER="claude",
        ANTHROPIC_API_KEY="sk-ant-present",
    )
    base.update(overrides)
    return base


def test_prod_requires_anthropic_key_when_claude():
    with pytest.raises(ValueError, match="ANTHROPIC_API_KEY is required"):
        Settings(**_prod(ANTHROPIC_API_KEY=""))


def test_prod_rejects_provider_without_a_runtime():
    with pytest.raises(ValueError, match="no implemented agent runtime"):
        Settings(**_prod(LLM_PROVIDER="gemini"))


def test_prod_still_rejects_mock_provider():
    with pytest.raises(ValueError, match="must not be 'mock'"):
        Settings(**_prod(LLM_PROVIDER="mock"))


def test_prod_rejects_passwordless_dev_login():
    with pytest.raises(ValueError, match="DEV_ALLOW_PASSWORDLESS_LOGIN must be false"):
        Settings(**_prod(DEV_ALLOW_PASSWORDLESS_LOGIN=True))


def test_prod_valid_claude_config_is_accepted():
    s = Settings(**_prod())
    assert s.LLM_PROVIDER == "claude"
    assert s.ANTHROPIC_API_KEY == "sk-ant-present"


def test_dev_with_claude_and_no_key_does_not_block_boot():
    s = Settings(**_prod(APP_ENV="development", ANTHROPIC_API_KEY=""))
    assert s.APP_ENV == "development"
