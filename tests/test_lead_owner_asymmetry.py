"""A lead's Owner is optional in Staffing and always set on the Services path.

This is `test_lead_source_asymmetry.py` happening a second time, to a second
column, for the same reason — so it gets the same file.

0099 made `leads.owner_user_id` nullable. The reason is Staffing's "Not
assigned" lead: a lead arrives against an account, nobody has picked it up yet,
and it is the team's to take. Only `StaffingService` writes NULL there.

What 0099 did NOT do is relax the READ contract. `LeadResponse.owner_user_id`
stayed `uuid.UUID`, so pydantic refuses to serialise the row — and a list
response is all-or-nothing, so ONE unassigned lead returns 500 for the whole
Leads page.

The comment sitting three lines below that field in `src/schemas/lead.py` warns
about precisely this, naming `source_channel` as the time it happened before.
The warning was written, and then not applied to the field above it.

A nullable column has THREE contracts, not two:

    what the column permits   -> nullable (0099)
    what a WRITER must supply -> the Services path still always sets one
    what a READER may get     -> MUST admit None
"""

from __future__ import annotations

import inspect
import re
import types
import typing
from pathlib import Path

from src.models.lead import Lead
from src.schemas.lead import LeadCreate, LeadResponse
from src.services.lead_service import LeadService


def _admits_none(annotation: object) -> bool:
    """True when `annotation` is a union that includes None."""
    if typing.get_origin(annotation) in (typing.Union, types.UnionType):
        return type(None) in typing.get_args(annotation)
    return annotation is type(None)


def test_the_column_permits_no_owner():
    """0099. NULL is how a Staffing lead says "nobody has taken this yet"."""
    assert Lead.__table__.c.owner_user_id.nullable is True


def test_the_READ_contract_admits_an_unowned_lead():
    """The contract 0099 missed, and it costs a page.

    Reachable today on the SERVICES surface: `/api/v1/leads` is outside the
    Staffing route allow-list, but an `org_admin` using the division switcher
    reads Staffing rows through it. One unassigned lead, and every other lead
    on that page disappears behind a 500.
    """
    field = LeadResponse.model_fields["owner_user_id"]
    assert _admits_none(field.annotation), field.annotation


def test_the_services_create_path_never_makes_an_unowned_lead():
    """`POST /leads` is the human path, and it still always sets an owner.

    There is no `owner_user_id` on `LeadCreate` at all — the Services path
    assigns the actor, so a person cannot create an ownerless lead even by
    omission. Nullability is for the Staffing queue, not for the Services form:
    a Services lead with no owner is a lead nobody is chasing, and the stale
    lead nag skips unowned rows, so it would never even be noticed.
    """
    assert "owner_user_id" not in LeadCreate.model_fields
    assert "owner_user_id=self.actor.user_id" in inspect.getsource(LeadService.create)


def test_only_the_staffing_service_writes_an_unowned_lead():
    """The one writer of NULL, so the exception cannot spread quietly.

    If a second module starts assigning `owner_user_id = None`, the Services
    guarantee above stops being true of every row the Services page reads, and
    this file's reasoning no longer holds.
    """
    root = Path(__file__).resolve().parents[1] / "src"
    writers = {
        path.relative_to(root).as_posix()
        for path in root.rglob("*.py")
        # Attribute assignment only. `owner_user_id=None` as a keyword is a
        # LIST FILTER ("any owner"), not a write — agent_read_tools does that.
        if re.search(r"\.owner_user_id\s*=\s*None", path.read_text(encoding="utf-8"))
    }
    assert writers <= {"services/staffing_service.py"}, writers
