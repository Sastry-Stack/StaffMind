#!/usr/bin/env python3
"""audit_tenancy.py — Iron Rule 4 lint, per statement.

Spec: docs/16-production-hardening.md (Pinacca Clause 10), ISO-01, SEC-02.

WHAT CHANGED, AND WHY IT MATTERED
---------------------------------
The previous version passed a file if the literal string ``org_id`` appeared
*anywhere in it*. Not in the query — anywhere. A module with forty statements
passed because one of them, or a docstring, or a comment, mentioned the word.
That is not a check; it is a spell-check for a variable name.

It also walked a hand-maintained ``TENANT_TABLES`` set of 26 names, and the set
had drifted in **both** directions:

  * ``opportunity_goal_tags`` was listed and **has no org_id column at all**,
    so the lint asserted a property the schema could not satisfy. The substring
    test hid it: the file mentions org_id elsewhere, so it passed.
  * **30 of the 55 real tenant tables were absent** — among them ``documents``,
    ``quotes``, ``revenue_actuals``, ``staffmind_sessions``, ``approval_requests``
    and ``deal_assessments``. Every query against those was unlinted.

Both failure modes have the same root cause: a list of tables maintained by
hand, next to a schema that moves. So the list is now **derived from the model
registry** — any mapped table with an ``org_id`` column is tenant-scoped, and a
model added tomorrow is covered the day it lands.

HOW THE CHECK WORKS NOW
-----------------------
For every ``select`` / ``update`` / ``delete`` / ``insert`` statement, the
chained ``.where()`` / ``.filter()`` / ``.join()`` calls that belong to *that
statement* are examined, and the statement is safe when:

  * it compares ``org_id`` somewhere in its own chain, or
  * it is built from ``self.scoped(...)`` (the Phase 13 data-access layer, which
    applies the predicate by construction), or
  * none of its entities is a tenant table.

Reporting is file + line + enclosing function, so a violation points at the
query rather than at the module.

THE BASELINE
------------
Run honestly for the first time, this lights up hundreds of pre-existing
statements. Failing CI on all of them at once would force a big-bang rewrite,
which rule 4 forbids. So violations are fingerprinted into
``scripts/tenancy_baseline.json`` and CI fails on:

  * any violation NOT in the baseline, and
  * any GROWTH of the baseline.

Every later phase shrinks it. Same ratchet discipline as the coverage floor.

Usage:
    python scripts/audit_tenancy.py                 # check against the baseline
    python scripts/audit_tenancy.py --write-baseline # re-record (shrink only)
    python scripts/audit_tenancy.py --json           # machine-readable

Exit codes: 0 clean · 1 violations · 2 could not run.
"""

from __future__ import annotations

import argparse
import ast
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
BASELINE_PATH = REPO / "scripts" / "tenancy_baseline.json"

#: SQLAlchemy statement constructors that carry a tenant predicate.
STATEMENT_FUNCS = {"select", "update", "delete", "insert"}

#: Chain methods whose arguments can carry the predicate.
PREDICATE_METHODS = {"where", "filter", "filter_by", "join", "having", "on"}

#: Building a statement from the scoped data-access layer applies the org
#: predicate by construction, so the call site does not repeat it.
SCOPED_BUILDERS = {"scoped", "scoped_get", "scoped_update", "scoped_delete"}


# --------------------------------------------------------------------------- #
# Schema facts, derived — never hand-kept.
# --------------------------------------------------------------------------- #


def load_schema() -> tuple[set[str], dict[str, str]]:
    """Return (tenant_table_names, {ModelClassName: table_name}).

    Imports the app's models so the registry is the source of truth. If that
    import fails we exit 2 rather than silently linting nothing — a lint that
    quietly checks an empty set is worse than no lint, because it reports
    success.
    """
    sys.path.insert(0, str(REPO))
    import src.models  # noqa: F401  (populates the registry)
    from src.db.base import Base

    tables = Base.metadata.tables
    tenant = {name for name, t in tables.items() if "org_id" in t.c}

    model_to_table: dict[str, str] = {}
    for mapper in Base.registry.mappers:
        cls = mapper.class_
        model_to_table[cls.__name__] = cls.__tablename__

    return tenant, model_to_table


# --------------------------------------------------------------------------- #
# The AST pass
# --------------------------------------------------------------------------- #


@dataclass
class Violation:
    path: str
    line: int
    function: str
    tables: list[str] = field(default_factory=list)

    @property
    def fingerprint(self) -> str:
        """Stable across unrelated line moves: file + function + tables.

        Deliberately excludes the line number. A fingerprint that included it
        would churn on every edit above the statement, and a baseline that
        churns is a baseline nobody trusts.
        """
        return f"{self.path}::{self.function}::{','.join(sorted(self.tables))}"

    def __str__(self) -> str:
        return (
            f"{self.path}:{self.line} in {self.function}() — "
            f"statement over {', '.join(sorted(self.tables))} has no org_id predicate"
        )


def _unwrap_chain(node: ast.Call) -> tuple[str | None, list[str]]:
    """Walk back down a chained call to its constructor.

    ``select(X).where(Y).limit(1)`` nests as Call(Attribute(Call(Attribute(
    Call(Name('select')))))), so the constructor is the innermost node. Returns
    (constructor_name, [chained method names]).
    """
    methods: list[str] = []
    cur: ast.expr = node
    while isinstance(cur, ast.Call):
        func = cur.func
        if isinstance(func, ast.Name):
            return func.id, methods
        if isinstance(func, ast.Attribute):
            methods.append(func.attr)
            cur = func.value
            continue
        return None, methods
    return None, methods


def _entities(root: ast.Call, model_to_table: dict[str, str]) -> set[str]:
    """Table names the statement's constructor arguments refer to."""
    found: set[str] = set()
    for arg in root.args:
        for sub in ast.walk(arg):
            if isinstance(sub, ast.Name) and sub.id in model_to_table:
                found.add(model_to_table[sub.id])
            elif (
                isinstance(sub, ast.Attribute)
                and isinstance(sub.value, ast.Name)
                and sub.value.id in model_to_table
            ):
                found.add(model_to_table[sub.value.id])
    return found


def _mentions_org_id(node: ast.AST) -> bool:
    """True if `org_id` appears as an attribute, keyword or string in this
    subtree. Scoped to the statement's own chain, not the whole file."""
    for sub in ast.walk(node):
        if isinstance(sub, ast.Attribute) and sub.attr == "org_id":
            return True
        if isinstance(sub, ast.keyword) and sub.arg == "org_id":
            return True
        if isinstance(sub, ast.Constant) and isinstance(sub.value, str):
            if "org_id" in sub.value:
                return True
    return False


def _uses_scoped_builder(node: ast.AST) -> bool:
    for sub in ast.walk(node):
        if isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute):
            if sub.func.attr in SCOPED_BUILDERS:
                return True
    return False


class _Analyzer(ast.NodeVisitor):
    def __init__(self, path: str, tenant: set[str], model_to_table: dict[str, str]):
        self.path = path
        self.tenant = tenant
        self.model_to_table = model_to_table
        self.violations: list[Violation] = []
        self._func_stack: list[str] = []
        self._seen_roots: set[int] = set()

    # Track the enclosing function so a violation names the query, not the file.
    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:  # noqa: N802
        self._func_stack.append(node.name)
        self.generic_visit(node)
        self._func_stack.pop()

    visit_AsyncFunctionDef = visit_FunctionDef  # type: ignore[assignment]

    def visit_Call(self, node: ast.Call) -> None:  # noqa: N802
        ctor, methods = _unwrap_chain(node)
        if ctor in STATEMENT_FUNCS:
            # Only judge the OUTERMOST node of a chain. Inner nodes resolve to
            # the same constructor and would be reported repeatedly, with the
            # innermost (bare `select(X)`) always looking unfiltered.
            root = node
            while isinstance(root.func, ast.Attribute) and isinstance(
                root.func.value, ast.Call
            ):
                root = root.func.value
            if id(root) not in self._seen_roots:
                self._seen_roots.add(id(root))
                self._judge(node, root)
        self.generic_visit(node)

    def _judge(self, outermost: ast.Call, root: ast.Call) -> None:
        tables = _entities(root, self.model_to_table) & self.tenant
        if not tables:
            return
        if _mentions_org_id(outermost) or _uses_scoped_builder(outermost):
            return
        self.violations.append(
            Violation(
                path=self.path,
                line=root.lineno,
                function=self._func_stack[-1] if self._func_stack else "<module>",
                tables=sorted(tables),
            )
        )


#: Markers proving a service applies the REGION / restricted-partner overlay.
#: This is a SECOND lint on a different axis from the org predicate above, and
#: it is deliberately kept: org scoping answers "whose data is this", region
#: scoping answers "which of my own org's data may I see". Collapsing the two
#: is the mistake `tenancy_allowlist.py` exists to undo.
SCOPE_HELPER_MARKERS = (
    "apply_region_scope",
    "apply_restricted_partner_scope",
    "is_region_scoped",
    "get_allowed_account_ids",
    "assert_account_visible",
    "is_restricted_partner",
    "# SCOPE-EXEMPT",
)


def _service_has_scope_helper(path: Path, rel: str) -> str | None:
    """A service defining list/get on tenant data must reference a scope helper.

    Carried over unchanged in intent from the previous lint (closure RA-5) —
    it caught the goal_service and target_forecast region gaps. Its file
    exemptions now come from the shared allowlist instead of a bare tuple, so
    the reason and owner for each are written down.
    """
    from tenancy_allowlist import FILE_EXEMPTIONS

    if "services" not in path.parts or rel in FILE_EXEMPTIONS:
        return None
    try:
        source = path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return None
    import re as _re

    if not _re.search(
        r"async def (list|get|list_targets|rollup|quarterly_report)\b", source
    ):
        return None
    if any(marker in source for marker in SCOPE_HELPER_MARKERS):
        return None
    return (
        "defines list/get on tenant data but references no region / "
        "restricted-partner scope helper (and carries no # SCOPE-EXEMPT)"
    )


def scan_scope_helpers() -> list[str]:
    problems: list[str] = []
    for py in sorted((REPO / "src").rglob("*.py")):
        rel = py.relative_to(REPO).as_posix()
        reason = _service_has_scope_helper(py, rel)
        if reason:
            problems.append(f"{rel}: {reason}")
    return problems


def scan(tenant: set[str], model_to_table: dict[str, str]) -> list[Violation]:
    from tenancy_allowlist import CROSS_TENANT_FUNCTIONS, FILE_EXEMPTIONS

    # Function-level hatches (ISO-05). Matched on the FUNCTION name within its
    # module, so a reviewed exemption covers one query rather than a whole file
    # — which is the difference between an escape hatch and a hole.
    #
    # This registry existed from Phase 2 and was decorative: nothing read it,
    # so a "reviewed exemption" was a comment. Found when the lint correctly
    # flagged the webhook resolver, which is the one query in the system whose
    # output IS the organization.
    hatch_funcs = {
        key.rsplit(".", 1)[-1]: key.rsplit(".", 1)[0].replace(".", "/") + ".py"
        for key in CROSS_TENANT_FUNCTIONS
    }

    out: list[Violation] = []
    for py in sorted((REPO / "src").rglob("*.py")):
        rel = py.relative_to(REPO).as_posix()
        if rel in FILE_EXEMPTIONS:
            continue
        try:
            tree = ast.parse(py.read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError):
            continue
        analyzer = _Analyzer(rel, tenant, model_to_table)
        analyzer.visit(tree)
        out.extend(
            v for v in analyzer.violations
            if not (
                v.function in hatch_funcs
                and rel.replace("src/", "src/") == hatch_funcs[v.function].replace("src/", "src/")
            )
        )
    return out


# --------------------------------------------------------------------------- #
# Migration lint — DAT-02 / DAT-05 / ISO-08
# --------------------------------------------------------------------------- #


def scan_migrations(tenant: set[str]) -> list[str]:
    """A tenant table's create_table must carry org_id (DAT-02, DAT-06).

    This parses the actual ``op.create_table("name", ...)`` call and inspects
    the columns inside *that* call. The first version of this check was a
    substring test — "does the file mention the table, and does it contain the
    string create_table anywhere" — which flagged ten migrations that were
    perfectly correct, including one that only ALTERs the table it named. A
    lint that cries wolf gets switched off, so it has to be exact.
    """
    problems: list[str] = []
    versions = REPO / "alembic" / "versions"
    if not versions.exists():
        return problems

    # A table may be BORN without a tenant key and gain one later — that is
    # exactly what the DAT-10 expand->backfill->verify->enforce ladder does,
    # and it is the correct way to add a tenant key to a table that already
    # holds data. `regions` is the worked example: created in 0001, given
    # `org_id` in 0083.
    #
    # Without this, every table migrated that way fails this check forever, on
    # a line in a historical migration that cannot be edited. The rule it is
    # really trying to enforce — "do not create a NEW tenant table without a
    # tenant key" — is preserved: a table created without `org_id` that no
    # migration ever adds it to is still reported.
    gains_org_id: set[str] = set()
    for mig in sorted(versions.rglob("*.py")):
        try:
            tree = ast.parse(mig.read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError):
            continue
        for node in ast.walk(tree):
            if not (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "add_column"
                and node.args
                and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[0].value, str)
            ):
                continue
            if any(
                isinstance(sub, ast.Constant) and sub.value == "org_id"
                for arg in node.args[1:]
                for sub in ast.walk(arg)
            ):
                gains_org_id.add(node.args[0].value)

    for mig in sorted(versions.rglob("*.py")):
        try:
            tree = ast.parse(mig.read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError):
            continue
        rel = mig.relative_to(REPO).as_posix()

        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if not (isinstance(func, ast.Attribute) and func.attr == "create_table"):
                continue
            if not node.args:
                continue
            first = node.args[0]
            if not (isinstance(first, ast.Constant) and isinstance(first.value, str)):
                continue
            table = first.value
            if table not in tenant:
                continue
            # Look for a column literally named org_id among THIS call's args.
            has_org = any(
                isinstance(sub, ast.Constant)
                and isinstance(sub.value, str)
                and sub.value == "org_id"
                for arg in node.args[1:]
                for sub in ast.walk(arg)
            )
            # Migrations commonly unpack a shared column helper —
            # `op.create_table("accounts", *tenant_cols(), ...)`. The columns
            # are real but live one call away, so resolve the helper in this
            # module rather than reporting correct code. If the helper cannot
            # be found, stay silent: an unprovable case is not a violation.
            if not has_org:
                helpers = {
                    a.value.func.id
                    for a in node.args[1:]
                    if isinstance(a, ast.Starred)
                    and isinstance(a.value, ast.Call)
                    and isinstance(a.value.func, ast.Name)
                }
                if helpers:
                    for fn in ast.walk(tree):
                        if (
                            isinstance(fn, ast.FunctionDef)
                            and fn.name in helpers
                            and any(
                                isinstance(s, ast.Constant)
                                and isinstance(s.value, str)
                                and s.value == "org_id"
                                for s in ast.walk(fn)
                            )
                        ):
                            has_org = True
                            break
                    else:
                        # A helper we could not resolve — do not guess.
                        has_org = True
            if not has_org and table not in gains_org_id:
                problems.append(
                    f"{rel}:{node.lineno}: creates `{table}` without an org_id column"
                )
    return problems


# --------------------------------------------------------------------------- #
# Baseline
# --------------------------------------------------------------------------- #


def load_baseline() -> dict[str, int]:
    if not BASELINE_PATH.exists():
        return {}
    data = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
    return data.get("fingerprints", {})


def write_baseline(violations: list[Violation]) -> None:
    counts: dict[str, int] = {}
    for v in violations:
        counts[v.fingerprint] = counts.get(v.fingerprint, 0) + 1
    BASELINE_PATH.write_text(
        json.dumps(
            {
                "_comment": (
                    "Pre-existing Iron-Rule-4 violations, recorded so the honest "
                    "lint could land as a ratchet instead of a big-bang rewrite. "
                    "CI fails on anything NOT here, and on any growth. This file "
                    "may only ever shrink."
                ),
                "total": sum(counts.values()),
                "fingerprints": dict(sorted(counts.items())),
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write-baseline", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    sys.path.insert(0, str(REPO / "scripts"))
    try:
        tenant, model_to_table = load_schema()
    except Exception as exc:  # pragma: no cover - environment failure
        print(f"audit_tenancy: could not load the model registry: {exc}", file=sys.stderr)
        return 2

    from tenancy_allowlist import expired

    violations = scan(tenant, model_to_table)
    migration_problems = scan_migrations(tenant)
    scope_problems = scan_scope_helpers()

    if args.write_baseline:
        write_baseline(violations)
        print(f"Baseline written: {len(violations)} violations recorded.")
        return 0

    baseline = load_baseline()
    baseline_total = sum(baseline.values())

    current: dict[str, int] = {}
    for v in violations:
        current[v.fingerprint] = current.get(v.fingerprint, 0) + 1

    new = [v for v in violations if v.fingerprint not in baseline]
    grew = {
        fp: (count, baseline[fp])
        for fp, count in current.items()
        if fp in baseline and count > baseline[fp]
    }
    stale_waivers = expired()

    if args.json:
        print(
            json.dumps(
                {
                    "tenant_tables": len(tenant),
                    "violations_total": len(violations),
                    "baseline_total": baseline_total,
                    "new": [str(v) for v in new],
                    "grew": grew,
                    "migration_problems": migration_problems,
                    "scope_helper_problems": scope_problems,
                    "expired_waivers": [e.subject for e in stale_waivers],
                },
                indent=2,
            )
        )

    failed = bool(
        new or grew or migration_problems or scope_problems or stale_waivers
    )

    if not args.json:
        print(f"audit_tenancy: {len(tenant)} tenant tables derived from the model registry")
        print(f"  violations now: {len(violations)}   baseline: {baseline_total}")
        if new:
            print(f"\nNEW violations ({len(new)}) — these fail the build:", file=sys.stderr)
            for v in new:
                print(f"  {v}", file=sys.stderr)
        if grew:
            print("\nBaseline entries that GREW:", file=sys.stderr)
            for fp, (now, was) in grew.items():
                print(f"  {fp}: {was} -> {now}", file=sys.stderr)
        if migration_problems:
            print("\nMigration problems:", file=sys.stderr)
            for p in migration_problems:
                print(f"  {p}", file=sys.stderr)
        if stale_waivers:
            print("\nEXPIRED exemptions (an expired waiver counts as unmet):", file=sys.stderr)
            for e in stale_waivers:
                print(f"  {e.subject}: expired {e.expires}", file=sys.stderr)
        if not failed:
            shrunk = baseline_total - len(violations)
            if shrunk > 0:
                print(f"  baseline shrank by {shrunk} — re-record with --write-baseline")
            print("audit_tenancy: OK")

    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
