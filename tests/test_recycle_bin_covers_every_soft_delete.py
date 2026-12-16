"""Anything that can be soft-deleted must be reachable in the recycle bin.

THE RULE AND THE HOLE
---------------------
Rule 13 says business records are soft-delete-only and FULLY RECOVERABLE, with
exactly one governed exit (purge, from the bin, admin-only). `is_deleted` is
the promise; the recycle bin is how the promise is kept.

`Requirement` was given `SoftDeleteMixin` and a `delete_requirement` that sets
`is_deleted`, and `RecycleBinService.ENTITIES` was never told. The result is
worse than having no delete at all: a `staffing_head` is inside `DELETE_ROLES`,
so the button works — and the row, together with its CASCADE-owned
`requirement_positions` (the won and lost seats that ARE the Staffing outcome
ledger), becomes unlistable, unrestorable and unpurgeable, under an audit row
that says it was recoverable.

WHY A REGISTRY TEST AND NOT ANOTHER CASE
----------------------------------------
Adding `requirements` to the list fixes today. This test fixes the next one:
it derives the expected set from the models themselves, so the NEXT entity to
gain `SoftDeleteMixin` fails here on the day it is written, rather than the day
somebody tries to restore one.

`Document` is excluded deliberately and named below — it has its own restore
path (`DocumentService.restore`) because a document is reached through its
parent record, not listed on its own.
"""

from __future__ import annotations

import uuid

import pytest

from src.db.base import SoftDeleteMixin
from src.services.base import ActorContext
from src.services.recycle_bin_service import ENTITIES, RecycleBinService


def _actor() -> ActorContext:
    return ActorContext(
        org_id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        role="org_admin",
        region_id=uuid.uuid4(),
        is_restricted_partner=False,
    )


#: Soft-deletable models that do NOT belong in the bin, with the reason.
_EXEMPT: dict[str, str] = {
    "documents": "restored through its parent record (DocumentService.restore)",
}

#: PRE-EXISTING gaps, on the main line before the Staffing work and not fixed
#: by it. Each one soft-deletes with no restore path anywhere — verified: none
#: of these tables is ever assigned `is_deleted = False`. They are listed, not
#: exempted, because they are the same defect as `requirements` was and the
#: honest record is that they are outstanding, not acceptable.
#:
#: Fixing them is its own change: `quotes` is the closest to a business record
#: and the most likely to matter, `users` is a deactivation story rather than a
#: deletion one, and the two content tables are admin-authored. Nothing here
#: should be read as a decision that they are fine.
_KNOWN_GAPS: frozenset[str] = frozenset(
    {"email_templates", "knowledge_articles", "quotes", "users"}
)


def _soft_deletable_tables() -> set[str]:
    import src.models  # noqa: F401  (registers every mapper)

    from src.db.base import Base

    out: set[str] = set()
    for mapper in Base.registry.mappers:
        cls = mapper.class_
        if issubclass(cls, SoftDeleteMixin):
            out.add(cls.__tablename__)
    return out


def test_every_soft_deletable_record_has_a_way_back():
    missing = _soft_deletable_tables() - set(ENTITIES) - set(_EXEMPT) - _KNOWN_GAPS
    assert not missing, (
        f"{sorted(missing)} can be soft-deleted but is not in "
        "RecycleBinService.ENTITIES — deleting one is permanent in practice. "
        "Add it to ENTITIES with list_deleted/bulk_restore, or to _EXEMPT with "
        "the reason it is reached another way."
    )


def test_the_known_gaps_list_does_not_quietly_grow():
    """`_KNOWN_GAPS` is a record of debt, not a place to put new debt.

    Without this, the easiest way to pass the test above is to add a line to
    that set. Pinning the contents means doing so is a visible edit to a list
    whose docstring says it should only ever shrink.
    """
    assert _KNOWN_GAPS == frozenset({"email_templates", "knowledge_articles", "quotes", "users"})
    assert not (_KNOWN_GAPS & set(ENTITIES)), "fixed — remove it from _KNOWN_GAPS"


def test_requirements_is_one_of_them():
    """The case that prompted the file. Explicit, so a future ENTITIES edit
    that drops it fails by name rather than by set difference."""
    assert "requirements" in ENTITIES


#: entity name -> the service class that must answer for it.
_EXPECTED_SERVICE: dict[str, str] = {
    "accounts": "AccountService",
    "contacts": "ContactService",
    "leads": "LeadService",
    "opportunities": "OpportunityService",
    "requirements": "RequirementService",
    # The main StaffMind's documents (merged 2026-12-11 from exec-sso-exclusion-prod).
    "documents": "DocumentService",
}


@pytest.mark.parametrize("entity", sorted(set(ENTITIES)))
def test_every_registered_entity_resolves_to_its_own_service(entity: str):
    """A name in the list that no service answers is a 500 in the bin.

    `_service` is a chain of `if entity == ...` ending in a bare `return`, so a
    name it does not recognise silently yields the LAST branch's service rather
    than failing — which shows one entity's rows under another's heading. The
    `Validation` guard above it is what prevents that, and this is the test
    that keeps the two in step.
    """
    resolved = RecycleBinService(None, _actor())._service(entity)
    assert type(resolved).__name__ == _EXPECTED_SERVICE[entity]
    for required in ("list_deleted", "bulk_restore"):
        assert hasattr(resolved, required), f"{entity} -> {type(resolved).__name__}.{required}"
