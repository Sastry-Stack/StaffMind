"""The reconciliation arithmetic, without a database.

006 §6 ends the migration pipeline with a reconciliation report and a
sign-off. This file pins the part that decides what the numbers MEAN, which is
where a reconciliation is won or lost: a report that miscounts one bucket is
worse than no report, because a signature will be put against it.

The claims worth protecting, in order of how much damage getting them wrong
would do:

  1. an IN-FLIGHT row is not an imported one;
  2. an unaccounted row outranks every other status;
  3. refusals do not block a sign-off, unaccounted rows do;
  4. the overall verdict is the WORST entity, never an average.
"""

from __future__ import annotations

import pytest

from src.services.migration_reconciliation_rules import (
    BUCKETS,
    KNOWN_STATUSES,
    VERDICT_CLEAN,
    VERDICT_DISCREPANCY,
    VERDICT_IN_PROGRESS,
    VERDICT_NOT_STARTED,
    VERDICT_RECONCILED_WITH_REFUSALS,
    bucket_for,
    may_sign,
    overall_verdict,
    reconcile_entity,
    tally,
)


# ── classification ───────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "status,bucket",
    [
        ("committed", "imported"),
        ("duplicate", "already_held"),
        ("rejected", "refused"),
        ("failed", "refused"),
        ("pending_review", "in_flight"),
        ("accepted", "in_flight"),
    ],
)
def test_every_importer_status_lands_in_one_bucket(status: str, bucket: str):
    assert bucket_for(status) == bucket


def test_accepted_is_in_flight_and_not_imported():
    """The single most misleading number available on this report.

    `accepted` means a human approved the row. It does NOT mean a record
    exists — the commit has not run. Counting it as imported would let a
    report say "1,019 imported" about a job that has created nothing, and that
    is the number somebody signs.
    """
    assert bucket_for("accepted") == "in_flight"
    assert "accepted" not in BUCKETS["imported"]


def test_a_duplicate_is_not_a_failure():
    """Its own bucket, because it is the DESIRED outcome of a re-run.

    006 §6 relies on this — "idempotency makes re-runs safe" — so a delta
    re-run reports thousands of already-held rows and that is success, not
    loss. Folding them into `refused` would make every safe re-run look like a
    catastrophe.
    """
    assert bucket_for("duplicate") == "already_held"
    assert "duplicate" not in BUCKETS["refused"]


def test_an_unrecognised_status_is_surfaced_not_swallowed():
    """A status this module has never heard of is exactly the row worth
    knowing about. Guessing which side it falls on would put a wrong number in
    a report whose only purpose is to be trusted."""
    assert bucket_for("teleported") is None
    counts = tally(["committed", "teleported"])
    assert counts["unknown"] == 1
    assert counts["imported"] == 1


def test_the_known_status_set_is_derived_from_the_buckets():
    """One source of truth. A status added to a bucket must not also need
    adding to a second list that could drift out of step."""
    assert KNOWN_STATUSES == frozenset().union(*BUCKETS.values())
    assert "committed" in KNOWN_STATUSES


# ── the two discrepancies ────────────────────────────────────────────────────


def test_a_clean_entity_reconciles_with_no_gaps():
    line = reconcile_entity(
        source_rows=12,
        counts=tally(["committed"] * 12),
        live_records=12,
    )
    assert line["verdict"] == VERDICT_CLEAN
    assert line["unaccounted"] == 0
    assert line["live_gap"] == 0


def test_rows_missing_from_the_ledger_are_unaccounted():
    """`source_rows` said 20 and the ledger can only place 18.

    This is a defect in the IMPORTER, not in the data — two rows were read
    from the file and then vanished from the job. It has to be loud, because
    no other number on the report notices.
    """
    line = reconcile_entity(
        source_rows=20,
        counts=tally(["committed"] * 18),
        live_records=18,
    )
    assert line["unaccounted"] == 2
    assert line["verdict"] == VERDICT_DISCREPANCY


def test_records_deleted_after_import_show_as_a_live_gap():
    """The case the ledger alone cannot see.

    The ledger is adamant that 12 rows committed. Only counting the live
    records knows that three have since been deleted — which is precisely why
    the report compares two independent sources instead of trusting one.
    """
    line = reconcile_entity(
        source_rows=12,
        counts=tally(["committed"] * 12),
        live_records=9,
    )
    assert line["live_gap"] == 3
    assert line["verdict"] == VERDICT_DISCREPANCY


def test_more_live_records_than_this_run_created_is_also_reported():
    """A NEGATIVE gap: something else put records under this source key — an
    earlier migration run, or a hand-edited record. Reported rather than
    clamped to zero, because "extra records appeared" is as worth knowing as
    "records disappeared", and clamping would hide one of the two."""
    line = reconcile_entity(
        source_rows=5,
        counts=tally(["committed"] * 5),
        live_records=8,
    )
    assert line["live_gap"] == -3
    assert line["verdict"] == VERDICT_DISCREPANCY


def test_an_unknown_status_alone_is_enough_to_flag_a_discrepancy():
    """Even with the arithmetic balancing. A row in a state nobody can
    classify means the report cannot honestly claim completeness."""
    line = reconcile_entity(
        source_rows=2,
        counts=tally(["committed", "teleported"]),
        live_records=1,
    )
    assert line["unaccounted"] == 0
    assert line["verdict"] == VERDICT_DISCREPANCY


# ── verdicts ─────────────────────────────────────────────────────────────────


def test_refusals_reconcile_rather_than_fail():
    """A migration with EXPLAINED refusals is reconciled. One with unexplained
    gaps is not. That distinction is the whole point of the report — otherwise
    every real migration reads as failed, and the verdict stops meaning
    anything."""
    line = reconcile_entity(
        source_rows=20,
        counts=tally(["committed"] * 18 + ["rejected", "failed"]),
        live_records=18,
    )
    assert line["verdict"] == VERDICT_RECONCILED_WITH_REFUSALS
    assert line["refused"] == 2


def test_in_flight_rows_keep_an_entity_in_progress():
    line = reconcile_entity(
        source_rows=10,
        counts=tally(["committed"] * 8 + ["pending_review", "accepted"]),
        live_records=8,
    )
    assert line["verdict"] == VERDICT_IN_PROGRESS


def test_a_discrepancy_outranks_in_progress():
    """Order matters. A report that says "in progress" while rows are
    unaccounted for buries the finding under a status that sounds routine, and
    the reader moves on."""
    line = reconcile_entity(
        source_rows=10,
        counts=tally(["committed"] * 5 + ["pending_review"]),
        live_records=5,
    )
    assert line["unaccounted"] == 4
    assert line["verdict"] == VERDICT_DISCREPANCY


def test_nothing_imported_is_not_started_rather_than_clean():
    """An empty entity must never read as success. "Clean" on a migration
    nobody has run is the most dangerous possible false positive."""
    line = reconcile_entity(source_rows=0, counts=tally([]), live_records=0)
    assert line["verdict"] == VERDICT_NOT_STARTED


# ── sign-off ─────────────────────────────────────────────────────────────────


def test_a_clean_or_refusals_only_reconciliation_may_be_signed():
    assert may_sign(VERDICT_CLEAN)[0] is True
    assert may_sign(VERDICT_RECONCILED_WITH_REFUSALS)[0] is True


def test_a_discrepancy_cannot_be_signed_and_says_why():
    ok, why = may_sign(VERDICT_DISCREPANCY)
    assert ok is False
    assert why and "discrepancy" in why.lower()
    # The refusal names what to DO. "Not ready" would leave the reader unable
    # to tell an investigation from a queue to clear.
    assert "before signing" in why


def test_in_progress_cannot_be_signed_and_names_the_queue():
    ok, why = may_sign(VERDICT_IN_PROGRESS)
    assert ok is False
    assert why and "review" in why.lower()


def test_not_started_cannot_be_signed():
    ok, why = may_sign(VERDICT_NOT_STARTED)
    assert ok is False
    assert why and "nothing to reconcile" in why.lower()


def test_every_verdict_has_a_signing_answer():
    """A verdict with no `may_sign` branch would fall through to a default and
    either block a legitimate sign-off or, worse, permit one."""
    for verdict in (
        VERDICT_CLEAN, VERDICT_RECONCILED_WITH_REFUSALS,
        VERDICT_DISCREPANCY, VERDICT_IN_PROGRESS, VERDICT_NOT_STARTED,
    ):
        ok, why = may_sign(verdict)
        assert isinstance(ok, bool)
        assert ok or why, verdict


# ── the migration's overall verdict ──────────────────────────────────────────


def test_the_overall_verdict_is_the_worst_entity_not_an_average():
    """Three clean entities do not outvote one discrepancy.

    Averaging or majority-voting a verdict would let a real gap be outvoted by
    the entities that went fine — which is the exact failure a reconciliation
    exists to prevent.
    """
    assert overall_verdict([
        VERDICT_CLEAN, VERDICT_CLEAN, VERDICT_CLEAN, VERDICT_DISCREPANCY,
    ]) == VERDICT_DISCREPANCY


def test_in_progress_beats_refusals_which_beats_clean():
    assert overall_verdict(
        [VERDICT_CLEAN, VERDICT_IN_PROGRESS, VERDICT_RECONCILED_WITH_REFUSALS]
    ) == VERDICT_IN_PROGRESS
    assert overall_verdict(
        [VERDICT_CLEAN, VERDICT_RECONCILED_WITH_REFUSALS]
    ) == VERDICT_RECONCILED_WITH_REFUSALS


def test_a_partly_started_migration_is_in_progress_never_clean():
    """The flaw real data caught in this very rule.

    This test originally asserted CLEAN. Pointing the report at an org that
    had imported only its leads returned "clean" with `may_sign: True` — which
    would have let somebody sign off a migration whose accounts, contacts and
    opportunities had never been imported. An entity nobody has started is not
    an entity with nothing wrong with it.
    """
    assert overall_verdict([
        VERDICT_CLEAN, VERDICT_NOT_STARTED, VERDICT_NOT_STARTED,
        VERDICT_NOT_STARTED,
    ]) == VERDICT_IN_PROGRESS
    # ...and therefore cannot be signed.
    assert may_sign(VERDICT_IN_PROGRESS)[0] is False


def test_nothing_at_all_is_not_started():
    assert overall_verdict([]) == VERDICT_NOT_STARTED
    assert overall_verdict([VERDICT_NOT_STARTED] * 4) == VERDICT_NOT_STARTED
