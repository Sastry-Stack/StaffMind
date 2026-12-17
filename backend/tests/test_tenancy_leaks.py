
from __future__ import annotations

import ast
import inspect
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def test_digest_join_carries_the_org_equality() -> None:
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

    joined = "\n".join(ast.dump(c) for c in join_calls)
    assert joined.count("'org_id'") >= 2, (
        "The User <-> DigestSubscription join no longer compares org_id on both "
        "sides. A subscription whose org disagrees with its user's will render "
        "under the user's org — a cross-tenant read (M-4)."
    )


def test_digest_still_supports_the_all_tenant_sweep() -> None:
    from src.services.digest_service import DigestService

    sig = inspect.signature(DigestService.dispatch_due_subscriptions)
    org_param = sig.parameters.get("org_id")
    assert org_param is not None, "the org_id parameter was removed"
    assert org_param.default is None, (
        "dispatch_due_subscriptions must still default to the all-tenant sweep; "
        "requiring an org_id would stop the nightly digest for every org but one."
    )


def test_transcript_sweep_limits_per_org_not_globally() -> None:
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
    assert "MeetingTranscript.org_id == org_id" in src, (
        "the limited query is not filtered to one org, so the per-org limit "
        "does not partition anything."
    )


def _wipe_source() -> str:
    return (REPO / "scripts" / "wipe_data.py").read_text(encoding="utf-8")


def test_wipe_refuses_without_an_explicit_org_slug() -> None:
    src = _wipe_source()
    assert '"--org-slug"' in src, "wipe_data.py no longer accepts --org-slug"
    assert "--org-slug is required" in src, (
        "wipe_data.py no longer refuses when the target org is unnamed (H-13)."
    )


def test_wipe_refuses_outright_when_more_than_one_org_exists() -> None:
    src = _wipe_source()
    assert "_refuse_when_multi_tenant" in src, "the multi-tenant guard is gone (H-13)"
    assert "more than one organization" in src
    guard_pos = src.index("await _refuse_when_multi_tenant")
    for mode_call in ("await wipe_full(", "await wipe_pipeline(", "await wipe_demo("):
        assert guard_pos < src.index(mode_call), (
            f"{mode_call} is reachable before the multi-tenant guard runs."
        )


def test_wipe_guard_is_not_bypassed_by_force() -> None:
    src = _wipe_source()
    guard_pos = src.index("await _refuse_when_multi_tenant")
    confirm_pos = src.index("if not confirm(args.mode, args.force)")
    assert guard_pos < confirm_pos, (
        "--force now reaches the wipe before the multi-tenant guard runs."
    )


def test_make_targets_pass_the_org_slug() -> None:
    makefile = (REPO.parent / "Makefile").read_text(encoding="utf-8")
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
