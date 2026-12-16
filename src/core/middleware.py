"""Request middleware — request_id + tenancy context + audit envelope.

Spec: Iron Rule 4, docs/13-security-hardening.md, docs/16-production-hardening.md Clause 10.
"""

from __future__ import annotations

import time
import uuid

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response

from src.core.logging import get_logger, org_id_var, request_id_var, user_id_var

log = get_logger(__name__)


class RequestIdMiddleware(BaseHTTPMiddleware):
    """Generates / propagates an X-Request-Id header, and emits the one
    per-request log line this application has.

    Until now nothing recorded how long a request took. When Redis stopped
    answering on 2026-12-08, the fifteen minutes between the first blocked
    connect and the connection pool collapsing were visible in nothing: Azure
    was asked for p95 and had no p95 to give, because uvicorn's default access
    line carries no duration and there is no /metrics route. `http_request`
    below is that missing signal, and it is deliberately ONE emit site — a
    second one somewhere else is how two dashboards start disagreeing.

    It lives in this middleware rather than its own, because the line has to
    carry `request_id`, and `request_id` exists only inside the contextvar
    token set three lines down. A separate class would work only while it
    happened to be registered inside this one — an ordering accident that
    nothing would fail on the day someone reorders `main.py`, and the symptom
    would be silently un-correlatable logs rather than an error.
    """

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        request_id = request.headers.get("X-Request-Id") or str(uuid.uuid4())
        token = request_id_var.set(request_id)
        started = time.perf_counter()
        # If `call_next` raises, the status is decided above us (Starlette's
        # error middleware answers 500). Assuming it here keeps the slowest,
        # most interesting requests — the failing ones — in the data instead of
        # dropping exactly them.
        status_code = 500
        error: str | None = None
        try:
            response = await call_next(request)
            status_code = response.status_code
            response.headers["X-Request-Id"] = request_id
            return response
        except BaseException as exc:  # re-raised immediately; only observed
            error = type(exc).__name__
            raise
        finally:
            # Logged BEFORE the contextvar is reset — `inject_context` reads
            # it at emit time, so resetting first would leave this line with no
            # request_id, and an uncorrelatable duration is half a signal.
            #
            # Path and method only. No query string (it carries tokens on the
            # reset-password and SSO callbacks), no headers, no body.
            fields = {
                "method": request.method,
                "path": request.url.path,
                "status": status_code,
                "duration_ms": round((time.perf_counter() - started) * 1000, 2),
            }
            if error is not None:
                fields["error"] = error
            log.info("http_request", **fields)
            request_id_var.reset(token)


class TenancyContextMiddleware(BaseHTTPMiddleware):
    """Sets org_id + user_id context vars from the request state.

    Auth middleware (Phase 1) populates `request.state.org_id` and
    `request.state.user_id`. Until then, public endpoints (health, /, auth/*)
    operate with empty context.
    """

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        org_token = None
        user_token = None
        try:
            org_id = getattr(request.state, "org_id", None)
            user_id = getattr(request.state, "user_id", None)
            if org_id is not None:
                org_token = org_id_var.set(str(org_id))
            if user_id is not None:
                user_token = user_id_var.set(str(user_id))
            return await call_next(request)
        finally:
            if org_token is not None:
                org_id_var.reset(org_token)
            if user_token is not None:
                user_id_var.reset(user_token)
