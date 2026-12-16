"""Smoke test — app boots, /health and /version respond, and say something.

Production-hardening Clause 3 (3-state UI doesn't apply server-side, but
endpoint shape contract checks here).

The `/health` tests here used to assert the SHAPE of the payload and nothing
about what it said — the word `degraded` appeared only in a docstring blessing
it as expected. That is the test-side half of the 2026-12-08 outage: the
endpoint answered `degraded` for thirty minutes while Redis was down, exactly
as it had the day before, and no test anywhere would have noticed if it had
answered `degraded` forever. These assert the MEANING: an unused dependency
cannot move the verdict, and `ok` has to be reachable or there is nothing an
alert can be hung on.
"""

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
    assert body["phase"].startswith("Phase 0")


def _probe(result: str):
    async def _fake() -> str:
        return result

    return lambda *a, **k: _fake()


def _all_probes(monkeypatch, *, postgres="ok", redis="ok", http="ok") -> None:
    """Pin every dependency probe so the verdict under test is the handler's
    logic and not whatever happens to be running on this machine."""
    monkeypatch.setattr(health_mod, "_check_postgres", _probe(postgres))
    monkeypatch.setattr(health_mod, "_check_redis", _probe(redis))
    monkeypatch.setattr(health_mod, "_check_http", _probe(http))


@pytest.mark.asyncio
async def test_health_endpoint_shape(client: AsyncClient) -> None:
    """The reported services are exactly the declared ones.

    `HEALTH_SERVICES` is what `scripts/check_deploy.py` pins its diagnosis
    table against, so a dependency added to the handler and not to the
    constant would ship a service the deploy verifier answers
    "(unknown service)" about. This is the half of that chain that watches the
    endpoint; tests/test_check_deploy.py watches the other half.
    """
    resp = await client.get("/api/v1/health")
    assert resp.status_code in (200, 503)
    body = resp.json()
    assert set(body["services"]) == set(health_mod.HEALTH_SERVICES)
    assert body["status"] in {"ok", "degraded", "fail"}
    # The three nothing calls say so, whatever the probe found.
    for name in health_mod._NOT_IN_USE_SERVICES:
        assert body["services"][name] == "not_in_use"


@pytest.mark.asyncio
async def test_an_unused_dependency_never_moves_the_overall_status(
    monkeypatch, client: AsyncClient
) -> None:
    """The defect behind the 2026-12-08 blind spot, as a test.

    NATS, Meilisearch and MinIO have no caller in `src/`. With all three
    unreachable and both real dependencies fine, the only honest answer is
    `ok` — anything else is an alarm about nothing, and an alarm about nothing
    is why a half-hour Redis outage changed no signal.
    """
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
    """Not counting a dependency is not the same as not looking at it: the
    probe result survives under `not_in_use`, so the day NATS is lit whoever
    lights it can see whether it has been reachable all along."""
    _all_probes(monkeypatch, http="fail")
    body = (await client.get("/api/v1/health")).json()
    assert set(body["not_in_use"]) == set(health_mod._NOT_IN_USE_SERVICES)
    assert set(body["not_in_use"].values()) == {"fail"}


@pytest.mark.asyncio
async def test_health_can_actually_report_ok(
    monkeypatch, client: AsyncClient
) -> None:
    """Before this change `ok` was unreachable in production — `all_ok` counted
    five services of which three are never used, so `degraded` was the resting
    state and could not be alerted on."""
    _all_probes(monkeypatch)
    resp = await client.get("/api/v1/health")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"


@pytest.mark.asyncio
async def test_a_critical_dependency_down_still_fails_loudly(
    monkeypatch, client: AsyncClient
) -> None:
    """The inverse guard. Making the endpoint quieter must not make it quiet:
    Redis down is `fail` and 503, which is the signal that was missing."""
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
    """This probe used to accept anything under 500, so a 404 read as healthy.
    A 404 on a health path is a wrong path, a doubled prefix, or an ACA ingress
    page answering instead of the service — the three failures this probe
    exists to separate from "it is up"."""
    monkeypatch.setattr(
        health_mod.httpx, "AsyncClient", lambda **_kw: _FakeHttpClient(code)
    )
    assert await health_mod._check_http("meilisearch", "http://x/health") == expected


@pytest.mark.asyncio
async def test_request_id_header(client: AsyncClient) -> None:
    """X-Request-Id is generated by middleware and echoed in responses."""
    resp = await client.get("/api/v1/version")
    assert "x-request-id" in {k.lower() for k in resp.headers}


@pytest.mark.asyncio
async def test_request_id_pass_through(client: AsyncClient) -> None:
    """If client sends X-Request-Id, server preserves it."""
    rid = "test-12345"
    resp = await client.get("/api/v1/version", headers={"X-Request-Id": rid})
    assert resp.headers["x-request-id"] == rid


# -- the per-request log line ----------------------------------------------


class _Recorder:
    """Stands in for the module logger. Asserting on the emit site itself
    rather than on rendered output, so the test does not depend on whether
    structlog happens to be configured for JSON or for a console."""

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
    # `raise_app_exceptions=False`: /boom's RuntimeError is the point of the
    # test, and it must land as a 500 here the way it does in production
    # (Starlette's ServerErrorMiddleware sits outside this middleware).
    transport = ASGITransport(app=_mini_app(), raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        await c.get(path, params={"token": "secret"})


@pytest.mark.asyncio
async def test_every_request_logs_its_duration(monkeypatch) -> None:
    """Azure could not report p95 on 2026-12-08 because nothing emitted a
    per-request line at all — uvicorn's default access log carries no
    duration, and there is no /metrics route."""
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
    """Otherwise the requests we most want the latency of — the failing ones —
    are precisely the ones missing from the data, and a dashboard built on the
    survivors reads healthy through an outage."""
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
    """Reset-password and SSO callbacks put tokens in the query string, and a
    log line is the one place a secret outlives the request."""
    rec = _Recorder()
    monkeypatch.setattr(middleware_mod, "log", rec)

    await _drive("/ok")

    assert "secret" not in repr(rec.lines[0][1])


def test_a_silent_exception_still_names_itself() -> None:
    """`asyncio.wait_for` raises a bare TimeoutError, so `str(exc)` is empty —
    which is how a real probe failure reached the dev log as
    `health.redis_failed error=` and named nothing. A hang rather than a
    refusal is the exact signature of the 2026-12-08 outage, so it is the one
    detail the line cannot afford to drop."""
    assert health_mod._exc_detail(TimeoutError()) == "TimeoutError"
    assert health_mod._exc_detail(OSError("connection refused")) == "connection refused"
