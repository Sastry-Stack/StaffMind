
from __future__ import annotations

import time
import uuid

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response

from src.core.logging import get_logger, org_id_var, request_id_var, user_id_var

log = get_logger(__name__)


class RequestIdMiddleware(BaseHTTPMiddleware):

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        request_id = request.headers.get("X-Request-Id") or str(uuid.uuid4())
        token = request_id_var.set(request_id)
        started = time.perf_counter()
        status_code = 500
        error: str | None = None
        try:
            response = await call_next(request)
            status_code = response.status_code
            response.headers["X-Request-Id"] = request_id
            return response
        except BaseException as exc:
            error = type(exc).__name__
            raise
        finally:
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
