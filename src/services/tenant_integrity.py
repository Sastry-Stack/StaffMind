"""Does any record point at a parent in another tenant?

THE CONTROL PHASE 12 PROMISED AND DID NOT BUILD
-----------------------------------------------
H-12 is that ~107 foreign keys point into tenant tables without carrying the
tenant. Phase 12's plan said composite keys would close them, and that until
they all landed, "a daily integrity sweep asserts zero rows whose parent's org
differs from their own". The composite keys landed for 14 relationships; the
sweep was never written. So for the rest there has been neither a guarantee nor
a detector.

This is the detector.

WHY IT READS THE SCHEMA INSTEAD OF A LIST
-----------------------------------------
Phase 2's lesson, learned the expensive way: `enforce_guardrails` walked a
hand-maintained set of 26 table names that had drifted in BOTH directions — it
named a table with no `org_id` column at all, and omitted thirty real tenant
tables including `documents`, `quotes` and `revenue_actuals`. A list that must
be edited whenever the schema changes is a list that will be wrong.

So the relationships come from `pg_constraint`: every foreign key whose child
and parent are both tenant tables. A new table with a new foreign key is swept
the day it is created, by nobody's decision.

RELATIONSHIPS THE DATABASE ALREADY GUARANTEES ARE SKIPPED
---------------------------------------------------------
A composite `(org_id, child_col) → parent(org_id, id)` key makes a violation
unrepresentable, so checking it is spending a table scan to confirm Postgres
works. Those are reported as `enforced` and not queried. The number that
matters is `unenforced` — relationships where this sweep is the only thing
looking.

IT REPORTS. IT DOES NOT REPAIR.
-------------------------------
A row whose parent is in another organization is ambiguous by nature: it might
want re-pointing at a parent in its own org, or deleting, and the two are not
interchangeable. Guessing — silently, nightly, against live data — would be
worse than the defect. So this names rows and stops.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.logging import get_logger

log = get_logger(__name__)

#: Foreign keys that are cross-tenant BY DESIGN and must never be reported.
#: Each is a deliberate Phase 12 ruling, repeated here because a sweep that
#: cries wolf nightly is one people stop reading.
EXPECTED_CROSS_TENANT: frozenset[tuple[str, str]] = frozenset({
    # A platform administrator acting on a tenant. The actor genuinely belongs
    # to another organization — that IS the record being kept.
    ("audit_logs", "user_id"),
    # Provenance. Phase 11 cloned global regions per org and kept a pointer to
    # the row each clone came from; it is cross-org by construction.
    ("regions", "source_region_id"),
})


@dataclass(frozen=True)
class Violation:
    child: str
    column: str
    parent: str
    rows: int

    def __str__(self) -> str:
        return f"{self.child}.{self.column} -> {self.parent}: {self.rows} row(s)"


@dataclass
class SweepResult:
    checked: int = 0
    enforced: int = 0
    skipped_by_design: int = 0
    violations: list[Violation] = field(default_factory=list)

    @property
    def clean(self) -> bool:
        return not self.violations

    def summary(self) -> str:
        return (
            f"{self.checked} unenforced relationship(s) checked, "
            f"{self.enforced} already guaranteed by a composite key, "
            f"{self.skipped_by_design} cross-tenant by design, "
            f"{len(self.violations)} violation(s)"
        )


_RELATIONSHIPS_SQL = """
SELECT
    con.conrelid::regclass::text  AS child,
    att.attname                   AS column_name,
    con.confrelid::regclass::text AS parent,
    EXISTS (
        SELECT 1 FROM pg_constraint c2
        WHERE c2.contype = 'f'
          AND c2.conrelid = con.conrelid
          AND c2.confrelid = con.confrelid
          AND pg_get_constraintdef(c2.oid) LIKE '%org_id%'
          AND pg_get_constraintdef(c2.oid) LIKE '%' || att.attname || '%'
    ) AS has_composite
FROM pg_constraint con
JOIN unnest(con.conkey) WITH ORDINALITY AS k(attnum, ord) ON true
JOIN pg_attribute att ON att.attrelid = con.conrelid AND att.attnum = k.attnum
WHERE con.contype = 'f'
  AND array_length(con.conkey, 1) = 1
  AND con.confrelid <> con.conrelid
  -- both ends must actually be tenant tables; `organizations` is the registry
  -- itself and has no org_id, so it drops out here rather than by name.
  AND EXISTS (SELECT 1 FROM pg_attribute a WHERE a.attrelid = con.conrelid
                AND a.attname = 'org_id' AND NOT a.attisdropped)
  AND EXISTS (SELECT 1 FROM pg_attribute a WHERE a.attrelid = con.confrelid
                AND a.attname = 'org_id' AND NOT a.attisdropped)
ORDER BY 1, 2
"""


async def sweep(session: AsyncSession, *, include_enforced: bool = False) -> SweepResult:
    """Count rows whose parent belongs to a different organization.

    `include_enforced` re-checks relationships a composite key already
    guarantees. Off by default — it is a table scan to confirm the database
    enforces its own constraints — but useful once, right after a migration
    adds one, to prove the key is doing what its name claims.
    """
    result = SweepResult()
    rows = (await session.execute(text(_RELATIONSHIPS_SQL))).all()

    for rel in rows:
        pair = (rel.child, rel.column_name)
        if pair in EXPECTED_CROSS_TENANT:
            result.skipped_by_design += 1
            continue
        if rel.has_composite and not include_enforced:
            result.enforced += 1
            continue

        # Identifiers come from pg_catalog, not from input.
        sql = (
            f"SELECT count(*) FROM {rel.child} ch "  # noqa: S608
            f"JOIN {rel.parent} pa ON pa.id = ch.{rel.column_name} "
            f"WHERE ch.{rel.column_name} IS NOT NULL "
            f"AND pa.org_id <> ch.org_id"
        )
        bad = (await session.execute(text(sql))).scalar_one()
        result.checked += 1
        if bad:
            result.violations.append(
                Violation(rel.child, rel.column_name, rel.parent, int(bad))
            )

    if result.violations:
        log.error(
            "tenant_integrity.violations",
            count=len(result.violations),
            detail=[str(v) for v in result.violations],
        )
    else:
        log.info("tenant_integrity.clean", summary=result.summary())
    return result
