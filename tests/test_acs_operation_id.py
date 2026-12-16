"""The ACS operation id must be OURS.

Without it every send landed in the ledger as the literal "acs-accepted", so
"did this specific message reach them?" could not be answered in Azure at all —
which is exactly the question that came up the first time a message went
missing.
"""

from __future__ import annotations

import uuid

from src.notifications.providers.acs import AcsEmailProvider
from src.notifications.providers.base import OutboundMessage


class _FakePoller:
    def result(self):  # pragma: no cover - not used when poll=False
        return {"id": "server-generated", "status": "Succeeded"}


def _message() -> OutboundMessage:
    return OutboundMessage(
        to=("a@b.test",), subject="s", html=None, text="t",
        from_address="staffmind-dev@example.azurecomm.net",
    )


def test_the_operation_id_is_ours_and_is_reported(monkeypatch):
    seen: dict = {}

    class _FakeClient:
        @classmethod
        def from_connection_string(cls, _cs):
            return cls()

        def begin_send(self, payload, **kwargs):
            seen["operation_id"] = kwargs.get("operation_id")
            return _FakePoller()

    import azure.communication.email as sdk

    monkeypatch.setattr(sdk, "EmailClient", _FakeClient)

    p = AcsEmailProvider(connection_string="endpoint=x;accesskey=y", sender="s@d.test")
    result = p._send_sync(p._to_acs_payload(_message()))

    # Supplied, not left to the service — and the SAME id is what the audit
    # ledger records, so a row can be traced in Azure.
    assert seen["operation_id"], "no operation_id was sent to ACS"
    uuid.UUID(seen["operation_id"])            # a real id, not a placeholder
    assert result.message_id == seen["operation_id"]
    assert result.message_id != "acs-accepted"
