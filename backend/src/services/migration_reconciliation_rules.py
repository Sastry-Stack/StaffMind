
from __future__ import annotations

from typing import Any


_IMPORTED = frozenset({"committed"})

_ALREADY_HELD = frozenset({"duplicate"})

_REFUSED = frozenset({"rejected", "failed"})

_IN_FLIGHT = frozenset({"pending_review", "accepted"})

BUCKETS: dict[str, frozenset[str]] = {
    "imported": _IMPORTED,
    "already_held": _ALREADY_HELD,
    "refused": _REFUSED,
    "in_flight": _IN_FLIGHT,
}

KNOWN_STATUSES: frozenset[str] = frozenset().union(*BUCKETS.values())


VERDICT_NOT_STARTED = "not_started"
VERDICT_IN_PROGRESS = "in_progress"
VERDICT_RECONCILED_WITH_REFUSALS = "reconciled_with_refusals"
VERDICT_CLEAN = "clean"
VERDICT_DISCREPANCY = "discrepancy"


def bucket_for(status: str) -> str | None:
    for name, statuses in BUCKETS.items():
        if status in statuses:
            return name
    return None


def tally(statuses: list[str]) -> dict[str, int]:
    counts = {name: 0 for name in BUCKETS}
    counts["unknown"] = 0
    for status in statuses:
        counts[bucket_for(status) or "unknown"] += 1
    return counts


def reconcile_entity(
    *,
    source_rows: int,
    counts: dict[str, int],
    live_records: int,
) -> dict[str, Any]:
    placed = sum(counts.get(b, 0) for b in (*BUCKETS, "unknown"))
    unaccounted = source_rows - placed
    live_gap = counts.get("imported", 0) - live_records

    return {
        "source_rows": source_rows,
        "imported": counts.get("imported", 0),
        "already_held": counts.get("already_held", 0),
        "refused": counts.get("refused", 0),
        "in_flight": counts.get("in_flight", 0),
        "unknown": counts.get("unknown", 0),
        "live_records": live_records,
        "unaccounted": unaccounted,
        "live_gap": live_gap,
        "verdict": _verdict(counts, source_rows, unaccounted, live_gap),
    }


def _verdict(
    counts: dict[str, int], source_rows: int, unaccounted: int, live_gap: int,
) -> str:
    if unaccounted != 0 or live_gap != 0 or counts.get("unknown", 0) > 0:
        return VERDICT_DISCREPANCY
    if source_rows == 0:
        return VERDICT_NOT_STARTED
    if counts.get("in_flight", 0) > 0:
        return VERDICT_IN_PROGRESS
    if counts.get("refused", 0) > 0:
        return VERDICT_RECONCILED_WITH_REFUSALS
    return VERDICT_CLEAN


SIGNABLE_VERDICTS = frozenset({VERDICT_CLEAN, VERDICT_RECONCILED_WITH_REFUSALS})


def may_sign(verdict: str) -> tuple[bool, str | None]:
    if verdict in SIGNABLE_VERDICTS:
        return True, None
    if verdict == VERDICT_DISCREPANCY:
        return False, (
            "Rows are unaccounted for, or the live record count disagrees with "
            "the import ledger. Resolve the discrepancy before signing — a "
            "signed reconciliation is the evidence the cutover rests on."
        )
    if verdict == VERDICT_IN_PROGRESS:
        return False, (
            "Rows are still awaiting review, or accepted but not yet "
            "committed. Finish the queue first: an in-flight row is not an "
            "imported record."
        )
    return False, (
        "Nothing has been imported for this entity yet, so there is nothing "
        "to reconcile."
    )


def overall_verdict(entity_verdicts: list[str]) -> str:
    if not entity_verdicts:
        return VERDICT_NOT_STARTED
    for worst in (
        VERDICT_DISCREPANCY,
        VERDICT_IN_PROGRESS,
        VERDICT_RECONCILED_WITH_REFUSALS,
    ):
        if worst in entity_verdicts:
            return worst
    if all(v == VERDICT_NOT_STARTED for v in entity_verdicts):
        return VERDICT_NOT_STARTED
    if VERDICT_NOT_STARTED in entity_verdicts:
        return VERDICT_IN_PROGRESS
    return VERDICT_CLEAN
