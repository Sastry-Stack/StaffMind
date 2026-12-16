"""H-13 closure — first_contact_at fires on first activity, NOT on SQL approve.

Verifies the LeadService contract on the in-memory record (the same logic
exists at the DB level). This is a pure-Python guard: any future refactor
that wires the field back into sql_approve must update this test
intentionally, with PM + DA sign-off, per Iron Rule 9.
"""

from __future__ import annotations

import inspect

from src.services.lead_service import LeadService


def test_sql_approve_does_not_set_first_contact_at() -> None:
    """LeadService.sql_approve must NOT contain the assignment that
    previously short-circuited the FR-L-10 clock."""
    src = inspect.getsource(LeadService.sql_approve)
    # The pre-H-13 code had: `lead.first_contact_at = datetime.now(...)`.
    # If we ever re-introduce that line, this assert fails loudly.
    assert "lead.first_contact_at" not in src, (
        "H-13 regression: first_contact_at is being set in sql_approve."
    )


def test_record_first_contact_method_exists() -> None:
    """The method the ActivityService calls into must exist."""
    assert hasattr(LeadService, "record_first_contact_if_needed")
    sig = inspect.signature(LeadService.record_first_contact_if_needed)
    assert "lead_id" in sig.parameters
