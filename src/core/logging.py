"""Structured JSON logging.

Spec: docs/13-security-hardening.md (no PII in logs), docs/02-architecture.md (observability).
Every log line includes org_id + user_id + request_id when in request context.
"""

from __future__ import annotations

import logging
import sys
from contextvars import ContextVar
from typing import Any

import structlog
from structlog.types import EventDict, Processor

from src.core.config import get_settings

# Context variables — set per request by middleware
request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)
org_id_var: ContextVar[str | None] = ContextVar("org_id", default=None)
user_id_var: ContextVar[str | None] = ContextVar("user_id", default=None)


def inject_context(_logger: Any, _method_name: str, event_dict: EventDict) -> EventDict:
    """Add request_id, org_id, user_id to every log line if set."""
    if (rid := request_id_var.get()) is not None:
        event_dict["request_id"] = rid
    if (oid := org_id_var.get()) is not None:
        event_dict["org_id"] = oid
    if (uid := user_id_var.get()) is not None:
        event_dict["user_id"] = uid
    return event_dict


def configure_logging() -> None:
    """Configure structlog + std logging. Called once at app startup."""
    settings = get_settings()

    logging.basicConfig(
        format="%(message)s",
        stream=sys.stdout,
        level=settings.APP_LOG_LEVEL,
    )

    processors: list[Processor] = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_log_level,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        inject_context,
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
    ]

    if settings.APP_ENV == "development":
        # Human-readable in dev
        processors.append(structlog.dev.ConsoleRenderer())
    else:
        # Structured JSON elsewhere
        processors.append(structlog.processors.JSONRenderer())

    structlog.configure(
        processors=processors,
        wrapper_class=structlog.stdlib.BoundLogger,
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=True,
    )


def get_logger(name: str | None = None) -> structlog.stdlib.BoundLogger:
    return structlog.get_logger(name)
