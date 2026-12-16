"""The tables that carry no tenant key, and why each one is allowed to.

WHERE THIS COMES FROM
---------------------
The reference implementation's scar, inherited rather than rediscovered: for a
table two tenants share, **every field is a zone question**. Not the table —
the field. A shared table is not wrong, but a shared table nobody decided on
is, and the decision has to be written down somewhere a reviewer will meet it.

`scripts/audit_tenancy.py` already asks the other half of this question: does
every QUERY against a tenant table carry an `org_id` predicate. It cannot ask
this one, because a table with no `org_id` column has no predicate to look for.
A table drops out of that lint simply by not having the column — which is
precisely the shape of mistake this file exists to catch.

THE RULE
--------
Exactly three tables carry no `org_id`, and each has a ruling below. **A fourth
fails the build.** Not because a fourth would be wrong, but because it must be
a decision somebody made and signed, rather than a column somebody forgot.

No database. This reads the SQLAlchemy metadata, so it runs in the fast CI step
alongside the route inventory.
"""

from __future__ import annotations

import os

#: table -> why it has no tenant key, and what keeps it safe without one.
#:
#: The second half is the part that matters. "It's reference data" is not a
#: ruling; "global rows are read-only to tenants and a tenant's own rows are
#: org-owned" is.
SHARED_TABLES: dict[str, str] = {
    "industry_types":
        "Phase 11's deliberate OPPOSITE ruling to regions. Industry types are "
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
        "Ruled on explicitly in Phase 12 (H-11 asked for a ruling, not a "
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
    """A guard on the guard.

    Every assertion below is a set operation against `Base.metadata.tables`.
    If the model registration import were ever dropped, that set would be
    empty or tiny and the real test would pass while checking nothing — the
    same vacuity `enforce_guardrails._enumerate_tenant_tables` shipped with.
    """
    from src.db.base import Base

    _tables_without_org_id()
    assert len(Base.metadata.tables) > 50, (
        f"only {len(Base.metadata.tables)} tables on the metadata; the model "
        "registry did not load and this file is asserting nothing"
    )


def test_no_table_escapes_tenancy_without_a_ruling():
    """THE test of this file.

    A new table with no `org_id` is invisible to the tenancy lint — it has no
    predicate to be missing — so this is the only thing standing between "we
    decided this is shared" and "someone forgot the column".
    """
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
    """A ruling for a table that now has a tenant key is a stale permission.

    `regions` sat in a list like this one until Phase 11 gave it an `org_id`.
    An entry left behind after that would still be excusing a table that no
    longer needs excusing, and the next reader would take it as current.
    """
    stale = sorted(set(SHARED_TABLES) - _tables_without_org_id())
    assert not stale, (
        f"SHARED_TABLES rules on tables that now carry an `org_id` (or no "
        f"longer exist): {stale}. Remove them."
    )


def test_every_ruling_says_what_keeps_the_table_safe():
    """"It's reference data" is a category, not a ruling.

    The entry has to name the thing that substitutes for the tenant key —
    read-only global rows, the platform gate, the token hash. Without that, a
    future reader cannot tell a considered decision from a shrug.
    """
    for table, ruling in SHARED_TABLES.items():
        assert len(ruling.strip()) > 120, (
            f"{table}: the ruling is too thin to be a decision"
        )
