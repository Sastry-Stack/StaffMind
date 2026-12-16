"""Auth — unauthenticated calls are rejected.

Spec: §05.01, Iron Rule 4 (cross-tenant returns 404, but missing token = 401).
"""

from __future__ import annotations

import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
async def test_accounts_requires_auth(client: AsyncClient) -> None:
    resp = await client.get("/api/v1/accounts")
    assert resp.status_code == 401
    body = resp.json()
    assert body["error"]["code"] == "UNAUTHORIZED"


@pytest.mark.asyncio
async def test_me_requires_auth(client: AsyncClient) -> None:
    resp = await client.get("/api/v1/auth/me")
    assert resp.status_code == 401
