"""The tenancy lint must actually check something.

This file exists because the thing it replaced did not. The previous
``audit_tenancy.py`` passed a file if the literal string ``org_id`` appeared
anywhere in it — in a docstring, in a comment, in one of forty statements. It
also walked a hand-maintained table list that had drifted in both directions:
it named ``opportunity_goal_tags``, which has no ``org_id`` column and
therefore could never satisfy the check, and it omitted 30 of the 55 real
tenant tables, including ``documents``, ``quotes``, ``revenue_actuals`` and
``approval_requests``.

Both failures share a cause: a list of tables maintained by hand beside a
schema that moves. So the tests below pin the two properties that make the new
lint trustworthy — the table set is DERIVED, and the check is PER STATEMENT —
and they do it behaviourally, by running the lint over synthetic modules and
asserting on what it reports. Asserting that the source contains the string
"ast" would be the same mistake one layer up.
"""

from __future__ import annotations

import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "scripts" / "audit_tenancy.py"


def _load():
    """Import the lint as a module so the internals can be driven directly."""
    import importlib.util

    for p in (str(REPO), str(REPO / "scripts")):
        if p not in sys.path:
            sys.path.insert(0, p)
    name = "audit_tenancy_under_test"
    spec = importlib.util.spec_from_file_location(name, SCRIPT)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    # Register BEFORE exec: the module defines a dataclass, and dataclasses
    # resolves annotations via sys.modules[cls.__module__]. Without this the
    # import raises AttributeError on None, which looks like a lint bug and
    # is really a test-harness bug.
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def lint():
    return _load()


@pytest.fixture(scope="module")
def schema(lint):
    return lint.load_schema()


# ----------------------------------------------------------- derived, not kept


def test_tenant_tables_are_derived_from_the_model_registry(schema) -> None:
    """The set comes from the schema, so it cannot drift.

    The specific regression: `documents` and `quotes` are real tenant tables
    that the old hand-kept list never mentioned, so every query against them
    was unlinted. If someone reintroduces a literal list, this fails the moment
    it falls behind.
    """
    tenant, _ = schema
    assert len(tenant) > 40, "suspiciously few tenant tables — is the registry loading?"
    for table in ("documents", "quotes", "revenue_actuals", "staffmind_sessions"):
        assert table in tenant, (
            f"{table} carries org_id but is not in the derived tenant set — "
            "the derivation is broken."
        )


def test_a_table_without_org_id_is_not_claimed_as_tenant_scoped(schema) -> None:
    """The inverse drift, which is the one that produced an impossible assertion.

    The old hand-kept list claimed `opportunity_goal_tags` was tenant-scoped
    while it had no `org_id` column at all — no query against it could ever
    have satisfied the check, and only the substring test kept that hidden.

    That table now genuinely IS tenant-scoped (Phase 12), so naming it here
    would assert the opposite of the truth. The invariant is asserted instead,
    which is what the test was always reaching for and cannot go stale: nothing
    may appear in the derived tenant set unless the model really carries the
    column.
    """
    from src.db.base import Base

    tenant, _ = schema
    for table in tenant:
        mapped = Base.metadata.tables.get(table)
        assert mapped is not None, f"{table} is in the tenant set but not mapped"
        assert "org_id" in mapped.c, (
            f"{table} is claimed as tenant-scoped but has no org_id column. "
            "The lint would be asserting a property the schema cannot satisfy."
        )
    assert "organizations" not in tenant, "the tenant registry is not itself tenant-scoped"


def test_no_hand_maintained_table_literal_came_back(lint) -> None:
    source = SCRIPT.read_text(encoding="utf-8")
    assert "TENANT_TABLES: set[str] = {" not in source, (
        "a hand-maintained tenant-table literal is back. That is the exact "
        "construct that drifted 30 tables out of date."
    )


# -------------------------------------------------- per statement, not per file


def _violations_for(lint, schema, code: str, tmp_path: Path) -> list:
    import ast

    tenant, model_to_table = schema
    tree = ast.parse(textwrap.dedent(code))
    analyzer = lint._Analyzer("probe.py", tenant, model_to_table)
    analyzer.visit(tree)
    return analyzer.violations


def test_an_unfiltered_statement_is_caught(lint, schema, tmp_path) -> None:
    v = _violations_for(
        lint,
        schema,
        """
        from sqlalchemy import select
        from src.models.quote import Quote
        async def f(session):
            return await session.execute(select(Quote).where(Quote.id == 1))
        """,
        tmp_path,
    )
    assert len(v) == 1
    assert v[0].tables == ["quotes"]
    assert v[0].function == "f", "the report must name the query, not just the file"


def test_a_filtered_statement_is_not_caught(lint, schema, tmp_path) -> None:
    v = _violations_for(
        lint,
        schema,
        """
        from sqlalchemy import select
        from src.models.quote import Quote
        async def f(self, session):
            return await session.execute(
                select(Quote).where(Quote.org_id == self.org_id)
            )
        """,
        tmp_path,
    )
    assert v == []


def test_org_id_elsewhere_in_the_file_does_not_launder_a_bad_query(
    lint, schema, tmp_path
) -> None:
    """THE regression this whole rewrite exists for.

    One good query, one bad one, in the same module. The old lint passed the
    file because the string `org_id` appeared *somewhere*. That is how 58
    unfiltered statements lived in a codebase whose tenancy lint was green.
    """
    v = _violations_for(
        lint,
        schema,
        """
        from sqlalchemy import select
        from src.models.quote import Quote
        from src.models.document import Document

        async def good(self, session):
            return await session.execute(
                select(Quote).where(Quote.org_id == self.org_id)
            )

        async def bad(self, session):
            return await session.execute(select(Document))
        """,
        tmp_path,
    )
    assert len(v) == 1, "the bad statement was laundered by the good one's org_id"
    assert v[0].function == "bad"
    assert v[0].tables == ["documents"]


def test_a_comment_mentioning_org_id_does_not_satisfy_the_check(
    lint, schema, tmp_path
) -> None:
    v = _violations_for(
        lint,
        schema,
        """
        from sqlalchemy import select
        from src.models.quote import Quote
        async def f(session):
            # org_id is handled by the caller, honest
            return await session.execute(select(Quote))
        """,
        tmp_path,
    )
    assert len(v) == 1, "a comment is not a predicate"


def test_the_scoped_builder_counts_as_scoped(lint, schema, tmp_path) -> None:
    """Phase 13's data-access layer applies the predicate by construction, so a
    call site built from it must not be reported — otherwise the lint would
    punish the very fix it is meant to drive."""
    v = _violations_for(
        lint,
        schema,
        """
        from src.models.quote import Quote
        async def f(self, session):
            return await session.execute(self.scoped(Quote).where(Quote.id == 1))
        """,
        tmp_path,
    )
    assert v == []


# ----------------------------------------------------------------- the ratchet


def test_the_baseline_exists_and_is_not_empty() -> None:
    """The baseline is what let an honest lint land without a big-bang rewrite.

    It is allowed to shrink and never to grow. An empty file would mean either
    every violation was fixed (celebrate, then delete this test) or the lint
    stopped finding anything (investigate).
    """
    import json

    path = REPO / "scripts" / "tenancy_baseline.json"
    assert path.exists(), "the ratchet baseline is missing"
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["total"] > 0
    assert data["fingerprints"], "baseline has a total but no fingerprints"


def test_lint_exits_zero_on_the_current_tree() -> None:
    """The gate itself. If this fails, someone added an unscoped query."""
    proc = subprocess.run(
        [sys.executable, str(SCRIPT)],
        cwd=REPO,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env={**__import__("os").environ, "PYTHONIOENCODING": "utf-8"},
    )
    assert proc.returncode == 0, (
        "audit_tenancy is failing.\n"
        f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
    )


# ------------------------------------------------------------- the allowlist


def test_exemptions_are_split_by_axis_and_justified() -> None:
    """Tenancy exemptions and region exemptions are different things.

    The old single list put `users` (org-scoped, merely not region-scoped)
    beside tables with no tenant key at all. Nobody re-reads twelve entries to
    find the two that mean something different, which is how a tenancy hole
    hides behind a region decision.
    """
    sys.path.insert(0, str(REPO / "scripts"))
    import tenancy_allowlist as al

    assert al.TENANT_EXEMPT_TABLES and al.REGION_EXEMPT_TABLES
    assert not (set(al.TENANT_EXEMPT_TABLES) & set(al.REGION_EXEMPT_TABLES)), (
        "a table cannot be both tenancy-exempt and region-exempt — that is the "
        "conflation this split exists to remove."
    )
    # `users` is the canonical example of the confusion.
    assert "users" in al.REGION_EXEMPT_TABLES
    assert "users" not in al.TENANT_EXEMPT_TABLES

    for registry in (al.TENANT_EXEMPT_TABLES, al.REGION_EXEMPT_TABLES, al.FILE_EXEMPTIONS):
        for key, ex in registry.items():
            assert ex.reason.strip(), f"{key} has no reason"
            assert ex.owner.strip(), f"{key} has no owner"
            assert ex.requirement.strip(), f"{key} names no requirement"


def test_no_tenant_exemption_is_still_an_open_defect() -> None:
    """Every remaining tenant exemption must be a DESIGN DECISION, not a defect.

    This test used to list the open defects and assert each carried an expiry.
    All three have now been closed — `regions` by Phase 11a, `bulk_import_rows`
    and `opportunity_goal_tags` by Phase 12 — so listing them by name would
    only rot. It asserts the invariant instead: if anything in here still says
    KNOWN DEFECT, it is work someone stopped halfway, and it must carry an end
    date rather than sit here forever."""
    sys.path.insert(0, str(REPO / "scripts"))
    import tenancy_allowlist as al

    for table, ex in al.TENANT_EXEMPT_TABLES.items():
        if "KNOWN DEFECT" in ex.reason:
            assert ex.expires is not None, (
                f"{table} is exempted permanently while describing itself as a "
                "defect. Permanent exemptions are for design choices only."
            )


def test_phase_12_tenant_keys_landed() -> None:
    """Tombstone for Phase 12, asserted from both ends like Phase 11a's.

    A deleted exemption proves nothing on its own — anyone can delete a line to
    quiet a lint. So this checks the thing the exemptions stood in for: that
    the models actually carry a tenant key now."""
    sys.path.insert(0, str(REPO / "scripts"))
    import tenancy_allowlist as al

    from src.models.bulk_import import BulkImportRow
    from src.models.goal import OpportunityGoalTag

    for model, table in ((BulkImportRow, "bulk_import_rows"),
                         (OpportunityGoalTag, "opportunity_goal_tags")):
        assert hasattr(model, "org_id"), (
            f"{model.__name__} lost its tenant key. If that is deliberate, "
            f"restore the `{table}` entry in scripts/tenancy_allowlist.py — "
            "tenancy inherited through a parent is finding H-11 and must be "
            "declared, not silently re-introduced."
        )
        assert table not in al.TENANT_EXEMPT_TABLES, (
            f"`{table}` is org-scoped now, so it must not be exempt."
        )


def test_password_reset_tokens_stays_exempt_on_purpose() -> None:
    """The one that was reviewed and deliberately NOT given a tenant key.

    Phase 12 closed its two companions, which is exactly when a table like this
    gets swept up for consistency. It must not be: /auth/reset-password is
    anonymous and finds its row by a globally-unique token hash, so an `org_id`
    predicate there could only be read off the row it just found."""
    sys.path.insert(0, str(REPO / "scripts"))
    import tenancy_allowlist as al

    ex = al.TENANT_EXEMPT_TABLES["password_reset_tokens"]
    assert ex.expires is None, (
        "password_reset_tokens is a design decision, not a deferred defect — "
        "giving it an expiry invites someone to 'fix' it on a deadline."
    )
    assert "KNOWN DEFECT" not in ex.reason


def test_regions_is_no_longer_exempt_because_it_is_org_scoped_now() -> None:
    """The tombstone for Phase 11a, asserted from both ends.

    An exemption that is merely deleted could be deleted by anyone, for any
    reason, including to quiet the lint. So this checks the thing the exemption
    was standing in for: that `Region` actually carries a tenant key. If the
    model were ever reverted, the allowlist entry would have to come back, and
    this test says so rather than silently passing on the absence."""
    sys.path.insert(0, str(REPO / "scripts"))
    import tenancy_allowlist as al

    from src.models.region import Region

    assert hasattr(Region, "org_id"), (
        "Region lost its tenant key. If that is deliberate, restore the "
        "`regions` entry in scripts/tenancy_allowlist.py — a table that is "
        "globally shared AND writable by tenant admins is finding C-9, and it "
        "must be declared, not silently re-introduced."
    )
    assert "regions" not in al.TENANT_EXEMPT_TABLES, (
        "`regions` is org-scoped now, so it must not be exempt from the "
        "tenancy lint."
    )


def test_no_exemption_has_already_expired() -> None:
    sys.path.insert(0, str(REPO / "scripts"))
    import tenancy_allowlist as al

    stale = al.expired()
    assert not stale, (
        "expired exemptions (§30.4: an expired waiver counts as unmet): "
        + ", ".join(e.subject for e in stale)
    )
