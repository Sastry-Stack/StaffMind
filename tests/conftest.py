"""pytest configuration — async test client + ephemeral env."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient

# Provide safe dev values BEFORE importing the app, so Settings doesn't fail on
# missing required env vars in CI without a .env file present.
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://pinacca:dev@localhost:5432/staffmind")
os.environ.setdefault("DATABASE_URL_SYNC", "postgresql://pinacca:dev@localhost:5432/staffmind")
os.environ.setdefault("JWT_SECRET_KEY", "test_secret_do_not_use_in_prod_32_chars_min")
os.environ.setdefault("APP_ENV", "development")
os.environ.setdefault("ENTRA_DEV_MOCK", "true")



@pytest.fixture(scope="session")
async def app():  # type: ignore[no-untyped-def]
    """Import the app lazily — env must be set first."""
    from src.main import create_app

    return create_app()


@pytest.fixture
async def client(app) -> AsyncIterator[AsyncClient]:  # type: ignore[no-untyped-def]
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c
