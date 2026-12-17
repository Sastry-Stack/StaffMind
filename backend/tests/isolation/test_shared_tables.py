
from __future__ import annotations

import os

SHARED_TABLES: dict[str, str] = {
    "industry_types":
        "The deliberate OPPOSITE ruling to regions. Industry types are "
        "pure LABELS — they are not an access-control dimension, and no FK "
        "repointing is needed to scope them — so they stay shared with a "
        "tenant overlay rather than being cloned per org. What keeps that "
        "safe: global rows are READ-ONLY to tenants, and a tenant's own custom "
        "rows are org-owned. Regions failed exactly this test and were "
        "org-scoped instead, because a tenant could rename and deactivate "
        "them AND they decide who sees what.",
    "organizations":
        "The tenant registry itself. It cannot carry a tenant key without "
        "being its own parent. Reads of it are gated by the platform-admin "
        "surface (`is_platform`, a column no API can set) rather than by an "
        "org predicate, which is why ADM-02 lists what a platform admin may "
        "see — counts and status, never a tenant's business rows.",
    "password_reset_tokens":
        "Ruled on explicitly (H-11 asked for a ruling, not a "
        "column). A row here is keyed by a single-use high-entropy token "
        "HASH, which IS the credential — the token is the authorisation, so "
        "an org predicate would add nothing an attacker could not already "
        "defeat by not having the token. The row also points at exactly one "
        "user, who belongs to exactly one org, so the tenant is recoverable "
        "for audit without being stored twice.",
}


def _tables_without_org_id() -> set[str]:
    os.environ.setdefault("TESTING", "1")
    import src.models  # noqa: F401 - registers every model on the metadata
    from src.db.base import Base

    return {
        name for name, table in Base.metadata.tables.items()
        if "org_id" not in table.c
    }


def test_the_metadata_actually_loaded():
    from src.db.base import Base

    _tables_without_org_id()
    assert len(Base.metadata.tables) > 50, (
        f"only {len(Base.metadata.tables)} tables on the metadata; the model "
        "registry did not load and this file is asserting nothing"
    )


def test_no_table_escapes_tenancy_without_a_ruling():
    undeclared = sorted(_tables_without_org_id() - set(SHARED_TABLES))
    assert not undeclared, (
        "These tables carry no `org_id` and nothing says why: "
        f"{undeclared}\n\n"
        "If the table is genuinely shared across tenants, add it to "
        "SHARED_TABLES in this file with the ruling — including what keeps it "
        "safe WITHOUT a tenant key, which is the part a reviewer needs. If it "
        "is not shared, it is missing its tenant key and every row in it "
        "belongs to everybody."
    )


def test_the_ruling_list_has_no_stale_entries():
    stale = sorted(set(SHARED_TABLES) - _tables_without_org_id())
    assert not stale, (
        f"SHARED_TABLES rules on tables that now carry an `org_id` (or no "
        f"longer exist): {stale}. Remove them."
    )


def test_every_ruling_says_what_keeps_the_table_safe():
    for table, ruling in SHARED_TABLES.items():
        assert len(ruling.strip()) > 120, (
            f"{table}: the ruling is too thin to be a decision"
        )
