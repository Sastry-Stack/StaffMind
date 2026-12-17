
from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from src.core.logging import get_logger

log = get_logger(__name__)


class SageError(Exception):

    code: str = "SAGE_ERROR"
    status_code: int = status.HTTP_500_INTERNAL_SERVER_ERROR

    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details or {}


class Unauthorized(SageError):
    code = "UNAUTHORIZED"
    status_code = status.HTTP_401_UNAUTHORIZED


class PermissionDenied(SageError):
    code = "PERMISSION_DENIED"
    status_code = status.HTTP_403_FORBIDDEN


class CrossTenantAccess(SageError):

    code = "NOT_FOUND"
    status_code = status.HTTP_404_NOT_FOUND


class AccountPendingApproval(SageError):

    code = "ACCOUNT_PENDING_APPROVAL"
    status_code = status.HTTP_403_FORBIDDEN


class NotFound(SageError):
    code = "NOT_FOUND"
    status_code = status.HTTP_404_NOT_FOUND


class Conflict(SageError):
    code = "CONFLICT"
    status_code = status.HTTP_409_CONFLICT


class DuplicateAccount(Conflict):
    code = "DUPLICATE_ACCOUNT"


class ResearchCapped(Conflict):

    code = "RESEARCH_CAPPED"

    def __init__(self, scope: str, message: str) -> None:
        super().__init__(message, details={"scope": scope})
        self.scope = scope


class UseThisNeedsConfirm(Conflict):

    code = "USE_THIS_NEEDS_CONFIRM"

    def __init__(self, *, field: str, current: str, new: str, source_url: str) -> None:
        super().__init__(
            f"This field already says {current}. Replace it with {new} from research?",
            details={"field": field, "current": current, "new": new, "source_url": source_url},
        )


class DegradedMode(SageError):
    code = "DEGRADED_MODE"
    status_code = status.HTTP_503_SERVICE_UNAVAILABLE


class Validation(SageError):
    code = "VALIDATION_ERROR"
    status_code = status.HTTP_422_UNPROCESSABLE_ENTITY


class RateLimited(SageError):
    code = "RATE_LIMITED"
    status_code = status.HTTP_429_TOO_MANY_REQUESTS


class BudgetExceeded(SageError):

    code = "BUDGET_EXCEEDED"
    status_code = status.HTTP_402_PAYMENT_REQUIRED


class AgentDisabled(SageError):

    code = "AGENT_DISABLED"
    status_code = status.HTTP_409_CONFLICT


def _error_response(
    code: str,
    message: str,
    status_code: int,
    details: dict[str, Any] | None = None,
) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"error": {"code": code, "message": message, "details": details or {}}},
    )


async def sage_error_handler(_request: Request, exc: SageError) -> JSONResponse:
    if exc.status_code >= 500:
        log.exception("sage_error", code=exc.code, message=exc.message, details=exc.details)
    else:
        log.info("sage_error", code=exc.code, message=exc.message, details=exc.details)
    return _error_response(exc.code, exc.message, exc.status_code, exc.details)


async def http_exception_handler(_request: Request, exc: StarletteHTTPException) -> JSONResponse:
    return _error_response(
        f"HTTP_{exc.status_code}",
        str(exc.detail),
        exc.status_code,
    )


async def validation_exception_handler(
    _request: Request, exc: RequestValidationError
) -> JSONResponse:
    errors = []
    for err in exc.errors():
        e = dict(err)
        ctx = e.get("ctx")
        if isinstance(ctx, dict):
            ctx = {k: (str(v) if isinstance(v, BaseException) else v) for k, v in ctx.items()}
            e["ctx"] = ctx
        errors.append(e)
    return _error_response(
        "VALIDATION_ERROR",
        "Request validation failed.",
        status.HTTP_422_UNPROCESSABLE_ENTITY,
        details={"fields": errors},
    )


async def unhandled_exception_handler(_request: Request, exc: Exception) -> JSONResponse:
    log.exception("unhandled_exception", error=str(exc))
    return _error_response(
        "INTERNAL_ERROR",
        "An unexpected error occurred.",
        status.HTTP_500_INTERNAL_SERVER_ERROR,
    )


def register_exception_handlers(app: FastAPI) -> None:
    app.add_exception_handler(SageError, sage_error_handler)  # type: ignore[arg-type]
    app.add_exception_handler(StarletteHTTPException, http_exception_handler)  # type: ignore[arg-type]
    app.add_exception_handler(RequestValidationError, validation_exception_handler)  # type: ignore[arg-type]
    app.add_exception_handler(Exception, unhandled_exception_handler)
