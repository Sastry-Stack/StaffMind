"""Iron Rule 8 — circuit breaker + DegradedMode coverage.

Closes H-1 (Teams) + H-3 (notifications dispatcher) contract.

These tests exercise the integration code WITHOUT real network — both Graph
and SMTP have GRAPH_DEV_MOCK / SMTP_DEV_MOCK toggles. The contract:

  * Mock paths return deterministic ids and never raise.
  * Real-path config-missing situations raise DegradedMode (not RuntimeError
    / KeyError) so the circuit-breaker path is always traversed.
"""

from __future__ import annotations

import asyncio

import pytest

from src.core.config import Settings
from src.core.exceptions import DegradedMode


def _override_settings(**overrides):
    """Build a Settings() with overrides; bypass env file."""
    base = {
        "DATABASE_URL": "postgresql+asyncpg://x/x",
        "DATABASE_URL_SYNC": "postgresql://x/x",
        "JWT_SECRET_KEY": "test_secret",
    }
    return Settings(**{**base, **overrides})  # type: ignore[call-arg]


def test_graph_mock_returns_deterministic_channel_id(monkeypatch: pytest.MonkeyPatch) -> None:
    from src.integrations import graph

    monkeypatch.setattr(
        graph, "get_settings", lambda: _override_settings(GRAPH_DEV_MOCK=True)
    )
    channel = asyncio.run(
        graph.create_opportunity_channel(opportunity_short_id="OPP-A3F2BC")
    )
    assert channel.channel_id.startswith("19:mock-opp-a3f2bc")
    assert channel.channel_name == "opp-opp-a3f2bc"


def test_graph_unconfigured_raises_degraded_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    """Mock OFF and credentials missing → DegradedMode, not RuntimeError."""
    from src.integrations import graph

    monkeypatch.setattr(
        graph,
        "get_settings",
        lambda: _override_settings(GRAPH_DEV_MOCK=False),
    )
    with pytest.raises(DegradedMode):
        asyncio.run(
            graph.create_opportunity_channel(opportunity_short_id="OPP-NOPE")
        )


def test_email_adapters_report_unconfigured_instead_of_crashing() -> None:
    """Missing configuration degrades and reports — it never raises at import.

    Replaces the old `integrations.smtp_email` cases: that module was deleted
    when outbound email moved behind the port, and "unconfigured" is now a
    property each adapter answers for itself.
    """
    from src.notifications.providers.acs import AcsEmailProvider
    from src.notifications.providers.base import OutboundMessage
    from src.notifications.providers.smtp import SmtpEmailProvider, SmtpTransport

    assert SmtpEmailProvider(
        transport=SmtpTransport(host="", port=587, from_address="")
    ).configured is False

    acs = AcsEmailProvider(connection_string="", sender="")
    assert acs.configured is False
    with pytest.raises(DegradedMode):
        asyncio.run(acs.send(OutboundMessage(
            to=("x@example.com",), subject="Hi", html=None, text="Body",
            from_address="no-reply@pinacca.com",
        )))
