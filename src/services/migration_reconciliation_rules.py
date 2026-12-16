"""Pure rules for the migration reconciliation report (006 §6).

The spec's pipeline ends with a **reconciliation report** and a sign-off:

    export → map → validate → stage → dedupe → import (idempotent on
    source_id) → reconciliation report (source count, imported, merged,
    quarantined, discrepancies) → Data Steward + Engineering sign-off

This module owns the ARITHMETIC and the CLASSIFICATION. No DB, no I/O — so
"what counts as a discrepancy" is testable without a database and lives in
exactly one place, the same discipline as `coach_rules` and `today_rules`.

Why a reconciliation is not a headcount
---------------------------------------
The report this replaces returned four numbers: how many accounts, contacts,
leads and opportunities the org holds. That cannot answer the only question a
migration asks — *did everything arrive?* — because it counts records that
existed before the migration, says nothing about the source, and reports the
same figure whether 1,019 rows landed or 12 did.

A reconciliation compares TWO INDEPENDENT SOURCES and shows the difference:

  1. the **import ledger** — every row of every job, by outcome; and
  2. the **live records** actually carrying that source key, counted now.

Either alone can be wrong in a way the other catches. The ledger says a row
committed; if someone has since deleted the record, only the live count knows.
The live count says 1,019 records exist; only the ledger knows that 27 rows
were refused and never became any of them.
"""

from __future__ import annotations

from typing import Any

# ── row outcomes → reconciliation buckets ────────────────────────────────────
#
# `bulk_import_rows.status` is the full lifecycle. Four of its six values are
# terminal and two are not, and conflating those two with anything else is how
# a report says "reconciled" about a job still sitting in someone's queue.
#
# The spec's vocabulary maps on as:
#   imported     ← its "imported"
#   already_held ← its "merged"      (dedup matched a record we already had)
#   refused      ← its "quarantined" (refused at upload, or failed at commit)

#: Rows that became a record.
_IMPORTED = frozenset({"committed"})

#: Rows deliberately NOT created because that record already exists. Not a
#: failure — the desired outcome of a re-run, and what makes a delta re-run
#: safe (006 §6: "idempotency makes re-runs safe").
_ALREADY_HELD = frozenset({"duplicate"})

#: Rows refused. `rejected` is refused at UPLOAD (a value we could not read);
#: `failed` is refused at COMMIT (a link we could not honour). Both are
#: quarantined in the spec's sense: staged, explained, and not imported.
_REFUSED = frozenset({"rejected", "failed"})

#: Rows still awaiting a decision. `accepted` is included deliberately: a row
#: a human has approved but that has not been committed yet is IN FLIGHT, not
#: imported. A migration with any of these is not finished, and a report that
#: quietly counted them as done would be the single most misleading number on
#: the page.
_IN_FLIGHT = frozenset({"pending_review", "accepted"})

BUCKETS: dict[str, frozenset[str]] = {
    "imported": _IMPORTED,
    "already_held": _ALREADY_HELD,
    "refused": _REFUSED,
    "in_flight": _IN_FLIGHT,
}

#: Every status the importer can write. Kept explicit so an UNKNOWN status is
#: surfaced rather than silently dropped from the totals — a row in a state
#: this module has never heard of is exactly the row worth knowing about.
KNOWN_STATUSES: frozenset[str] = frozenset().union(*BUCKETS.values())

# ── verdicts ─────────────────────────────────────────────────────────────────

#: Nothing was imported for this entity at all.
VERDICT_NOT_STARTED = "not_started"
#: Rows are still waiting on a human, or accepted but not committed.
VERDICT_IN_PROGRESS = "in_progress"
#: Every row is accounted for, and some were refused. NOT a failure — a
#: migration with explained refusals is reconciled; one with unexplained gaps
#: is not. The distinction is the whole point of the report.
VERDICT_RECONCILED_WITH_REFUSALS = "reconciled_with_refusals"
#: Every row of every job became a record or was already held.
VERDICT_CLEAN = "clean"
#: The two independent sources disagree, or rows are missing from the ledger.
#: The only verdict that must block a cutover.
VERDICT_DISCREPANCY = "discrepancy"


def bucket_for(status: str) -> str | None:
    """Which reconciliation bucket a row status belongs to, or None if the
    status is one this module does not know about."""
    for name, statuses in BUCKETS.items():
        if status in statuses:
            return name
    return None


def tally(statuses: list[str]) -> dict[str, int]:
    """Count row statuses into buckets.

    `unknown` is its own bucket rather than being folded into `refused` or
    dropped: a status we cannot classify is a defect in this module or a new
    importer state, and either way guessing which side it falls on would put a
    wrong number in a report whose entire purpose is to be trusted.
    """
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
    """One entity's reconciliation line.

    `source_rows`   — rows the uploaded files actually contained.
    `counts`        — `tally()` output over every row of those files.
    `live_records`  — records in the StaffMind carrying this source system RIGHT NOW,
                      counted independently of the ledger.

    Two discrepancies, deliberately kept apart because they mean different
    things and have different fixes:

      `unaccounted`  — rows the ledger cannot place. source_rows minus every
                       bucket. Non-zero means the ledger itself is incomplete,
                       which is a defect in the importer, not in the data.

      `live_gap`     — imported-per-the-ledger minus records that actually
                       exist. Non-zero means records were created and have
                       since been deleted (or never committed despite the row
                       saying so). NEGATIVE means MORE live records carry this
                       source key than these jobs created — an earlier
                       migration run, or a hand-edited record. Both directions
                       are worth reporting; only zero is silence.
    """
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
    # Discrepancy first: it outranks everything, because a report that says
    # "in progress" while rows are unaccounted for buries the finding under a
    # status that sounds routine.
    if unaccounted != 0 or live_gap != 0 or counts.get("unknown", 0) > 0:
        return VERDICT_DISCREPANCY
    if source_rows == 0:
        return VERDICT_NOT_STARTED
    if counts.get("in_flight", 0) > 0:
        return VERDICT_IN_PROGRESS
    if counts.get("refused", 0) > 0:
        return VERDICT_RECONCILED_WITH_REFUSALS
    return VERDICT_CLEAN


#: Verdicts that permit a sign-off. A migration is allowed to have REFUSALS —
#: rows the org has seen and chosen not to fix — but it is not allowed to have
#: rows nobody can account for, or work still in someone's queue.
SIGNABLE_VERDICTS = frozenset({VERDICT_CLEAN, VERDICT_RECONCILED_WITH_REFUSALS})


def may_sign(verdict: str) -> tuple[bool, str | None]:
    """Whether this verdict can be signed off, and why not if it cannot.

    The refusal names the verdict rather than saying "not ready", because
    "discrepancy" and "in progress" need completely different actions from the
    person reading it — one is an investigation, the other is a queue to clear.
    """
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
    """The migration's verdict across entities — the WORST one present.

    Deliberately pessimistic: four entities where three are clean and one has a
    discrepancy is a migration with a discrepancy. Averaging or majority-voting
    a verdict would let a real gap be outvoted by the entities that went fine.

    A PARTLY-RUN migration is IN PROGRESS, never clean. Found by pointing this
    at real data: an org that had imported only its leads got "clean" and
    `may_sign: True`, which would have let somebody sign off a migration whose
    accounts, contacts and opportunities had never been imported at all. An
    entity nobody has started is not an entity with nothing wrong with it.
    """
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
    # Some started, some not: work remains, so it cannot be signed.
    if VERDICT_NOT_STARTED in entity_verdicts:
        return VERDICT_IN_PROGRESS
    return VERDICT_CLEAN
