"""Phase 1 tenancy fixes — the three leaks that need no schema change.

These are the defects that are *wrong today* and become *exploitable* the
moment a second organization exists. None of them is reachable while the
deployment holds one org, which is exactly why none of them was ever caught:
with a single tenant, a missing org predicate and a correct one return the
same rows.

Each test here is written so it would have FAILED before the fix. Where a
behavioural test needs two orgs and a live database, the live twin lives in
`tests/integration/test_tenancy_phase1_live.py`; what is pinned here is the
structural property that makes the behaviour possible, because a structural
guard is the thing that survives someone "simplifying" the query later.

Deliberately NOT here: the region-by-code lookups in `leads_inbound.py` and
`webhooks.py` (finding C-10). Their fix is `Region.org_id == org.id`, and
`regions` has no `org_id` column until the Phase 11 migration. Adding a test
for a predicate that cannot be written would be a test asserting a wish.
That finding moves to Phase 11 and carries its own tombstone there.
"""

from __future__ import annotations

import ast
import inspect
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------- M-4 digest


def test_digest_join_carries_the_org_equality() -> None:
    """The one deliberately cross-tenant query must still join within a tenant.

    `dispatch_due_subscriptions` runs with `org_id=None` from the beat task and
    builds each recipient's ActorContext from `user.org_id`. The subscription
    and the user are therefore two different sources of truth for "whose org is
    this?", and the join is the only place they are reconciled.

    Without the equality, a subscription row whose `org_id` disagrees with its
    user's would be selected and then rendered under the USER's org — one
    tenant's digest assembled from another tenant's subscription row. The join
    condition is the fix, not a `.where()` afterwards: a filter can be dropped
    by a later refactor that "moves the org check up"; a join condition cannot
    be dropped without visibly changing the join.
    """
    from src.services import digest_service

    src = inspect.getsource(digest_service.DigestService.dispatch_due_subscriptions)
    tree = ast.parse(inspect.cleandoc(src))

    join_calls = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "join"
    ]
    assert join_calls, "dispatch_due_subscriptions no longer joins User — re-read this test"

    # The join's ON clause must mention org_id on BOTH sides of a comparison,
    # not merely contain the string somewhere in the function.
    joined = "\n".join(ast.dump(c) for c in join_calls)
    assert joined.count("'org_id'") >= 2, (
        "The User <-> DigestSubscription join no longer compares org_id on both "
        "sides. A subscription whose org disagrees with its user's will render "
        "under the user's org — a cross-tenant read (M-4)."
    )


def test_digest_still_supports_the_all_tenant_sweep() -> None:
    """The fix must not turn the fleet task into a single-org task.

    `org_id=None` is the beat task's mode and is deliberate — it is the one
    query in the system that spans tenants, and it is correct by construction
    because the actor is rebuilt per row. Tightening the join must not
    accidentally require an org_id argument, which would silently stop every
    org but one receiving digests.
    """
    from src.services.digest_service import DigestService

    sig = inspect.signature(DigestService.dispatch_due_subscriptions)
    org_param = sig.parameters.get("org_id")
    assert org_param is not None, "the org_id parameter was removed"
    assert org_param.default is None, (
        "dispatch_due_subscriptions must still default to the all-tenant sweep; "
        "requiring an org_id would stop the nightly digest for every org but one."
    )


# ------------------------------------------------------- M-7 transcript sweep


def test_transcript_sweep_limits_per_org_not_globally() -> None:
    """One tenant's backlog must not starve another tenant's safety net.

    This sweep is the net that catches transcripts whose inline processing was
    dropped. A single global `LIMIT 200` across all tenants means a busy org
    with 200+ stale rows consumes the entire budget every cycle, and a quiet
    org's dropped transcript is never re-enqueued — silent data loss for the
    tenant who did nothing wrong.

    The structural property: the limit is applied to a per-org query, and the
    constant says so in its name.
    """
    from src.jobs import tasks

    assert hasattr(tasks, "SWEEP_LIMIT_PER_ORG"), (
        "SWEEP_LIMIT_PER_ORG is gone — if the limit moved, it must still be "
        "per-org, and its name must say so (M-7)."
    )

    src = inspect.getsource(tasks._sweep_pending_transcripts)
    assert "SWEEP_LIMIT_PER_ORG" in src, "the sweep no longer uses the per-org limit"
    assert ".limit(200)" not in src, (
        "a bare global limit is back in the transcript sweep — that is the "
        "starvation bug (M-7)."
    )
    # The per-org query must actually be filtered by org, or the 'per-org'
    # limit is a per-org limit over an unfiltered set, which is the same bug.
    assert "MeetingTranscript.org_id == org_id" in src, (
        "the limited query is not filtered to one org, so the per-org limit "
        "does not partition anything."
    )


# ------------------------------------------------------------ H-13 wipe_data


def _wipe_source() -> str:
    return (REPO / "scripts" / "wipe_data.py").read_text(encoding="utf-8")


def test_wipe_refuses_without_an_explicit_org_slug() -> None:
    """JOB-11: a destructive script takes explicit scope.

    `--summary-only` is deliberately exempt — it reads and prints counts, and
    making an operator name an org to READ a summary is friction with no
    safety behind it.
    """
    src = _wipe_source()
    assert '"--org-slug"' in src, "wipe_data.py no longer accepts --org-slug"
    assert "--org-slug is required" in src, (
        "wipe_data.py no longer refuses when the target org is unnamed (H-13)."
    )


def test_wipe_refuses_outright_when_more_than_one_org_exists() -> None:
    """A TRUNCATE has no org predicate, so the only safe answer is 'no'.

    This is the part worth being stubborn about. It would be easy to make the
    script *look* tenant-aware — take `--org-slug`, print it, then TRUNCATE
    everything anyway. That is worse than refusing, because it reads as a
    safeguard. The refusal must be unconditional once a second org exists, for
    every mode, and it must point at the tool that CAN do a per-tenant delete.
    """
    src = _wipe_source()
    assert "_refuse_when_multi_tenant" in src, "the multi-tenant guard is gone (H-13)"
    assert "more than one organization" in src
    # The refusal must fire before anything is truncated.
    guard_pos = src.index("await _refuse_when_multi_tenant")
    for mode_call in ("await wipe_full(", "await wipe_pipeline(", "await wipe_demo("):
        assert guard_pos < src.index(mode_call), (
            f"{mode_call} is reachable before the multi-tenant guard runs."
        )


def test_wipe_guard_is_not_bypassed_by_force() -> None:
    """--force skips the typed confirmation, never the tenancy guard.

    The confirmation prompt is there to stop a slip of the hand; the guard is
    there to stop data loss that cannot be undone. `--force` exists for CI and
    must not be a way around the second one.
    """
    src = _wipe_source()
    guard_pos = src.index("await _refuse_when_multi_tenant")
    confirm_pos = src.index("if not confirm(args.mode, args.force)")
    assert guard_pos < confirm_pos, (
        "--force now reaches the wipe before the multi-tenant guard runs."
    )


def test_make_targets_pass_the_org_slug() -> None:
    """The operator-facing path must keep working, or the guard is a papercut.

    `make wipe-demo` / `wipe-pipeline` / `reset-db` are how this script is
    actually run. Adding a required argument to the script without threading it
    through the Makefile would break every one of them — a self-inflicted
    regression on the tenant that already exists, which is precisely what this
    programme's standing rule forbids.
    """
    makefile = (REPO / "Makefile").read_text(encoding="utf-8")
    assert "ORG_SLUG ?= pinacca" in makefile, "the ORG_SLUG default is gone"
    for target in ("--mode=demo", "--mode=pipeline", "--mode=full"):
        line = next(
            ln for ln in makefile.splitlines()
            if target in ln and "wipe_data.py" in ln and "--summary-only" not in ln
        )
        assert "--org-slug=$(ORG_SLUG)" in line, (
            f"the {target} make target does not pass --org-slug; it will now "
            f"fail at the argument check."
        )
