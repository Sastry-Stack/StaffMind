"""Typed domain exceptions + FastAPI handlers.

Spec: docs/04-api-contract.md §4.0 (error shape).
Every error returns { "error": { "code": "...", "message": "...", "details": {...} } }.
"""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from src.core.logging import get_logger

log = get_logger(__name__)


class SageError(Exception):
    """Base class for typed domain errors."""

    code: str = "SAGE_ERROR"
    status_code: int = status.HTTP_500_INTERNAL_SERVER_ERROR

    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details or {}


# ----- Auth + tenancy -----

class Unauthorized(SageError):
    code = "UNAUTHORIZED"
    status_code = status.HTTP_401_UNAUTHORIZED


class PermissionDenied(SageError):
    code = "PERMISSION_DENIED"
    status_code = status.HTTP_403_FORBIDDEN


class CrossTenantAccess(SageError):
    """Cross-tenant access — return 404 to avoid leaking existence (Iron Rule 4)."""

    code = "NOT_FOUND"
    status_code = status.HTTP_404_NOT_FOUND


class AccountPendingApproval(SageError):
    """The caller holds a valid session but no administrator has granted them
    a role yet, so they may not reach business data.

    403 rather than 401 on purpose: the token is GOOD and the client must not
    throw it away or bounce to the sign-in screen. The person is signed in —
    they simply have no authority yet, and the frontend renders a wall that
    tells them to ask an administrator.

    Distinct from `PermissionDenied`, which means "your role may not do THIS".
    This means "you do not have a role at all yet", and the code is what the
    frontend keys the wall off.
    """

    code = "ACCOUNT_PENDING_APPROVAL"
    status_code = status.HTTP_403_FORBIDDEN


# ----- Resources -----

class NotFound(SageError):
    code = "NOT_FOUND"
    status_code = status.HTTP_404_NOT_FOUND


class Conflict(SageError):
    code = "CONFLICT"
    status_code = status.HTTP_409_CONFLICT


class DuplicateAccount(Conflict):
    code = "DUPLICATE_ACCOUNT"


class ResearchCapped(Conflict):
    """Research may not spend: the org's monthly budget or one subject's cap is reached.

    `scope` is "org" or "subject"; the message is the sentence the screen shows.
    """

    code = "RESEARCH_CAPPED"

    def __init__(self, scope: str, message: str) -> None:
        super().__init__(message, details={"scope": scope})
        self.scope = scope


class UseThisNeedsConfirm(Conflict):
    """Use this would replace a value the user already typed (Talent Solutions).

    Not a refusal: the screen shows `current` and `new` and, if the person
    agrees, sends the same Use this again with `replace=true`."""

    code = "USE_THIS_NEEDS_CONFIRM"

    def __init__(self, *, field: str, current: str, new: str, source_url: str) -> None:
        super().__init__(
            f"This field already says {current}. Replace it with {new} from research?",
            details={"field": field, "current": current, "new": new, "source_url": source_url},
        )


# ----- Degraded mode (Iron Rule 8) -----

class DegradedMode(SageError):
    code = "DEGRADED_MODE"
    status_code = status.HTTP_503_SERVICE_UNAVAILABLE


# ----- Validation -----

class Validation(SageError):
    code = "VALIDATION_ERROR"
    status_code = status.HTTP_422_UNPROCESSABLE_ENTITY


# ----- Rate limit -----

class RateLimited(SageError):
    code = "RATE_LIMITED"
    status_code = status.HTTP_429_TOO_MANY_REQUESTS


# ----- Budget / cost ceiling (Phase 2a follow-up) -----

class BudgetExceeded(SageError):
    """The org has exhausted its AI budget (Organization.ai_budget_usd).

    Returns 402 Payment Required — the closest semantic HTTP status. Per
    Iron Rule 8 the agent call returns DegradedMode-equivalent surfacing:
    the UI shows a "budget exhausted" banner and the call doesn't silently
    fall back.
    """

    code = "BUDGET_EXCEEDED"
    status_code = status.HTTP_402_PAYMENT_REQUIRED


class AgentDisabled(SageError):
    """The org has disabled the requested agent via AgentSettings.

    Returns 409 Conflict — the agent exists but is administratively off
    in this org. UI shows a "this agent is disabled" banner with a link
    to AgentBuilder for sales_manager+ to re-enable.
    """

    code = "AGENT_DISABLED"
    status_code = status.HTTP_409_CONFLICT


# =========================================================================
# Handlers — wired into the FastAPI app in main.py
# =========================================================================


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
    # Pydantic v2 includes the raw Exception object in `ctx.error` when a
    # validator raises ValueError — that object isn't JSON-serializable and
    # blows up the response with a 500. Sanitize it before forwarding.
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
