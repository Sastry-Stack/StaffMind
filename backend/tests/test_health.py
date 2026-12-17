
from __future__ import annotations

import pytest
from httpx import ASGITransport, AsyncClient
from starlette.applications import Starlette
from starlette.responses import PlainTextResponse
from starlette.routing import Route

from src.core import middleware as middleware_mod
from src.core.middleware import RequestIdMiddleware
from src.routers import health as health_mod


@pytest.mark.asyncio
async def test_version_endpoint(client: AsyncClient) -> None:
    resp = await client.get("/api/v1/version")
    assert resp.status_code == 200
    body = resp.json()
    assert "app_version" in body
    assert "spec_version" in body
    assert body["phase"] == "production"


def _probe(result: str):
    async def _fake() -> str:
        return result

    return lambda *a, **k: _fake()


def _all_probes(monkeypatch, *, postgres="ok", redis="ok", http="ok") -> None:
    monkeypatch.setattr(health_mod, "_check_postgres", _probe(postgres))
    monkeypatch.setattr(health_mod, "_check_redis", _probe(redis))
    monkeypatch.setattr(health_mod, "_check_http", _probe(http))


@pytest.mark.asyncio
async def test_health_endpoint_shape(client: AsyncClient) -> None:
    resp = await client.get("/api/v1/health")
    assert resp.status_code in (200, 503)
    body = resp.json()
    assert set(body["services"]) == set(health_mod.HEALTH_SERVICES)
    assert body["status"] in {"ok", "degraded", "fail"}
    for name in health_mod._NOT_IN_USE_SERVICES:
        assert body["services"][name] == "not_in_use"


@pytest.mark.asyncio
async def test_an_unused_dependency_never_moves_the_overall_status(
    monkeypatch, client: AsyncClient
) -> None:
    _all_probes(monkeypatch, http="fail")
    resp = await client.get("/api/v1/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    for name in health_mod._NOT_IN_USE_SERVICES:
        assert body["services"][name] == "not_in_use"


@pytest.mark.asyncio
async def test_the_unused_probes_still_report_what_they_found(
    monkeypatch, client: AsyncClient
) -> None:
    _all_probes(monkeypatch, http="fail")
    body = (await client.get("/api/v1/health")).json()
    assert set(body["not_in_use"]) == set(health_mod._NOT_IN_USE_SERVICES)
    assert set(body["not_in_use"].values()) == {"fail"}


@pytest.mark.asyncio
async def test_health_can_actually_report_ok(
    monkeypatch, client: AsyncClient
) -> None:
    _all_probes(monkeypatch)
    resp = await client.get("/api/v1/health")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"


@pytest.mark.asyncio
async def test_a_critical_dependency_down_still_fails_loudly(
    monkeypatch, client: AsyncClient
) -> None:
    _all_probes(monkeypatch, redis="fail")
    resp = await client.get("/api/v1/health")
    assert resp.status_code == 503
    body = resp.json()
    assert body["status"] == "fail"
    assert body["services"]["redis"] == "fail"


class _FakeResponse:
    def __init__(self, status_code: int) -> None:
        self.status_code = status_code


class _FakeHttpClient:
    def __init__(self, status_code: int) -> None:
        self._status_code = status_code

    async def __aenter__(self) -> _FakeHttpClient:
        return self

    async def __aexit__(self, *_exc: object) -> bool:
        return False

    async def get(self, _url: str) -> _FakeResponse:
        return _FakeResponse(self._status_code)


@pytest.mark.parametrize(
    ("code", "expected"),
    [(200, "ok"), (204, "ok"), (404, "fail"), (403, "fail"), (503, "fail")],
)
@pytest.mark.asyncio
async def test_a_404_is_not_a_healthy_service(monkeypatch, code, expected) -> None:
    monkeypatch.setattr(
        health_mod.httpx, "AsyncClient", lambda **_kw: _FakeHttpClient(code)
    )
    assert await health_mod._check_http("meilisearch", "http://x/health") == expected


@pytest.mark.asyncio
async def test_request_id_header(client: AsyncClient) -> None:
    resp = await client.get("/api/v1/version")
    assert "x-request-id" in {k.lower() for k in resp.headers}


@pytest.mark.asyncio
async def test_request_id_pass_through(client: AsyncClient) -> None:
    rid = "test-12345"
    resp = await client.get("/api/v1/version", headers={"X-Request-Id": rid})
    assert resp.headers["x-request-id"] == rid


class _Recorder:

    def __init__(self) -> None:
        self.lines: list[tuple[str, dict]] = []

    def info(self, event: str, **fields: object) -> None:
        self.lines.append((event, dict(fields)))


def _mini_app() -> Starlette:
    async def ok(_request):  # type: ignore[no-untyped-def]
        return PlainTextResponse("ok")

    async def boom(_request):  # type: ignore[no-untyped-def]
        raise RuntimeError("kaboom")

    app = Starlette(routes=[Route("/ok", ok), Route("/boom", boom)])
    app.add_middleware(RequestIdMiddleware)
    return app


async def _drive(path: str) -> None:
    transport = ASGITransport(app=_mini_app(), raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        await c.get(path, params={"token": "secret"})


@pytest.mark.asyncio
async def test_every_request_logs_its_duration(monkeypatch) -> None:
    rec = _Recorder()
    monkeypatch.setattr(middleware_mod, "log", rec)

    await _drive("/ok")

    assert [e for e, _ in rec.lines] == ["http_request"]
    fields = rec.lines[0][1]
    assert fields["status"] == 200
    assert fields["method"] == "GET"
    assert fields["path"] == "/ok"
    assert isinstance(fields["duration_ms"], float)
    assert fields["duration_ms"] >= 0


@pytest.mark.asyncio
async def test_a_request_that_raises_is_still_measured(monkeypatch) -> None:
    rec = _Recorder()
    monkeypatch.setattr(middleware_mod, "log", rec)

    await _drive("/boom")

    assert [e for e, _ in rec.lines] == ["http_request"]
    fields = rec.lines[0][1]
    assert fields["status"] == 500
    assert fields["error"] == "RuntimeError"
    assert fields["duration_ms"] >= 0


@pytest.mark.asyncio
async def test_the_log_line_carries_no_query_string(monkeypatch) -> None:
    rec = _Recorder()
    monkeypatch.setattr(middleware_mod, "log", rec)

    await _drive("/ok")

    assert "secret" not in repr(rec.lines[0][1])


def test_a_silent_exception_still_names_itself() -> None:
    assert health_mod._exc_detail(TimeoutError()) == "TimeoutError"
    assert health_mod._exc_detail(OSError("connection refused")) == "connection refused"
