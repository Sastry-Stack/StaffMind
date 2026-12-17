
from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.logging import get_logger

log = get_logger(__name__)

EXPECTED_CROSS_TENANT: frozenset[tuple[str, str]] = frozenset({
    ("audit_logs", "user_id"),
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
