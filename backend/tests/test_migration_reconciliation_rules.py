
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
    assert bucket_for("accepted") == "in_flight"
    assert "accepted" not in BUCKETS["imported"]


def test_a_duplicate_is_not_a_failure():
    assert bucket_for("duplicate") == "already_held"
    assert "duplicate" not in BUCKETS["refused"]


def test_an_unrecognised_status_is_surfaced_not_swallowed():
    assert bucket_for("teleported") is None
    counts = tally(["committed", "teleported"])
    assert counts["unknown"] == 1
    assert counts["imported"] == 1


def test_the_known_status_set_is_derived_from_the_buckets():
    assert KNOWN_STATUSES == frozenset().union(*BUCKETS.values())
    assert "committed" in KNOWN_STATUSES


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
    line = reconcile_entity(
        source_rows=20,
        counts=tally(["committed"] * 18),
        live_records=18,
    )
    assert line["unaccounted"] == 2
    assert line["verdict"] == VERDICT_DISCREPANCY


def test_records_deleted_after_import_show_as_a_live_gap():
    line = reconcile_entity(
        source_rows=12,
        counts=tally(["committed"] * 12),
        live_records=9,
    )
    assert line["live_gap"] == 3
    assert line["verdict"] == VERDICT_DISCREPANCY


def test_more_live_records_than_this_run_created_is_also_reported():
    line = reconcile_entity(
        source_rows=5,
        counts=tally(["committed"] * 5),
        live_records=8,
    )
    assert line["live_gap"] == -3
    assert line["verdict"] == VERDICT_DISCREPANCY


def test_an_unknown_status_alone_is_enough_to_flag_a_discrepancy():
    line = reconcile_entity(
        source_rows=2,
        counts=tally(["committed", "teleported"]),
        live_records=1,
    )
    assert line["unaccounted"] == 0
    assert line["verdict"] == VERDICT_DISCREPANCY


def test_refusals_reconcile_rather_than_fail():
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
    line = reconcile_entity(
        source_rows=10,
        counts=tally(["committed"] * 5 + ["pending_review"]),
        live_records=5,
    )
    assert line["unaccounted"] == 4
    assert line["verdict"] == VERDICT_DISCREPANCY


def test_nothing_imported_is_not_started_rather_than_clean():
    line = reconcile_entity(source_rows=0, counts=tally([]), live_records=0)
    assert line["verdict"] == VERDICT_NOT_STARTED


def test_a_clean_or_refusals_only_reconciliation_may_be_signed():
    assert may_sign(VERDICT_CLEAN)[0] is True
    assert may_sign(VERDICT_RECONCILED_WITH_REFUSALS)[0] is True


def test_a_discrepancy_cannot_be_signed_and_says_why():
    ok, why = may_sign(VERDICT_DISCREPANCY)
    assert ok is False
    assert why and "discrepancy" in why.lower()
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
    for verdict in (
        VERDICT_CLEAN, VERDICT_RECONCILED_WITH_REFUSALS,
        VERDICT_DISCREPANCY, VERDICT_IN_PROGRESS, VERDICT_NOT_STARTED,
    ):
        ok, why = may_sign(verdict)
        assert isinstance(ok, bool)
        assert ok or why, verdict


def test_the_overall_verdict_is_the_worst_entity_not_an_average():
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
    assert overall_verdict([
        VERDICT_CLEAN, VERDICT_NOT_STARTED, VERDICT_NOT_STARTED,
        VERDICT_NOT_STARTED,
    ]) == VERDICT_IN_PROGRESS
    assert may_sign(VERDICT_IN_PROGRESS)[0] is False


def test_nothing_at_all_is_not_started():
    assert overall_verdict([]) == VERDICT_NOT_STARTED
    assert overall_verdict([VERDICT_NOT_STARTED] * 4) == VERDICT_NOT_STARTED
