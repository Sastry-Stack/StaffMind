
from __future__ import annotations

import inspect

from src.services.lead_service import LeadService


def test_sql_approve_does_not_set_first_contact_at() -> None:
    src = inspect.getsource(LeadService.sql_approve)
    assert "lead.first_contact_at" not in src, (
        "H-13 regression: first_contact_at is being set in sql_approve."
    )


def test_record_first_contact_method_exists() -> None:
    assert hasattr(LeadService, "record_first_contact_if_needed")
    sig = inspect.signature(LeadService.record_first_contact_if_needed)
    assert "lead_id" in sig.parameters
