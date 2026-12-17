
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


_EXEMPT: dict[str, str] = {
    "documents": "restored through its parent record (DocumentService.restore)",
}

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
    assert _KNOWN_GAPS == frozenset({"email_templates", "knowledge_articles", "quotes", "users"})
    assert not (_KNOWN_GAPS & set(ENTITIES)), "fixed — remove it from _KNOWN_GAPS"


def test_requirements_is_one_of_them():
    assert "requirements" in ENTITIES


_EXPECTED_SERVICE: dict[str, str] = {
    "accounts": "AccountService",
    "contacts": "ContactService",
    "leads": "LeadService",
    "opportunities": "OpportunityService",
    "requirements": "RequirementService",
    "documents": "DocumentService",
}


@pytest.mark.parametrize("entity", sorted(set(ENTITIES)))
def test_every_registered_entity_resolves_to_its_own_service(entity: str):
    resolved = RecycleBinService(None, _actor())._service(entity)
    assert type(resolved).__name__ == _EXPECTED_SERVICE[entity]
    for required in ("list_deleted", "bulk_restore"):
        assert hasattr(resolved, required), f"{entity} -> {type(resolved).__name__}.{required}"
