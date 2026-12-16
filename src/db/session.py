"""Async SQLAlchemy session factory + dependency.

Spec: docs/02-architecture.md (async everywhere), docs/20-development-conventions.md.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from src.core.config import get_settings


def _build_engine() -> AsyncEngine:
    settings = get_settings()
    return create_async_engine(
        settings.DATABASE_URL,
        pool_size=settings.DB_POOL_SIZE,
        max_overflow=settings.DB_MAX_OVERFLOW,
        pool_timeout=settings.DB_POOL_TIMEOUT_SECONDS,
        pool_pre_ping=True,
        echo=False,
    )


_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None


def get_engine() -> AsyncEngine:
    global _engine
    if _engine is None:
        _engine = _build_engine()
    return _engine


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    global _session_factory
    if _session_factory is None:
        _session_factory = async_sessionmaker(
            bind=get_engine(),
            class_=AsyncSession,
            expire_on_commit=False,
            autoflush=False,
        )
    return _session_factory


async def get_db_session() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency. Use as `Depends(get_db_session)`.

    Caller is responsible for filtering by org_id (Iron Rule 4). The session
    itself does not enforce — the audit_tenancy lint does, plus runtime checks
    in service-layer base class.
    """
    async with get_session_factory()() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


async def close_engine() -> None:
    """Dispose the engine's connection pool and reset the cached engine +
    session factory. Called at app shutdown AND after every Celery task (see
    `src.jobs.tasks._run`) — each task runs its own `asyncio.run()` event loop,
    and asyncpg connections bind to the loop they were created on, so a pooled
    connection must never survive across tasks (else: 'Future attached to a
    different loop'). Resetting both globals forces a fresh, loop-local engine
    per task."""
    global _engine, _session_factory
    if _engine is not None:
        await _engine.dispose()
    _engine = None
    _session_factory = None
