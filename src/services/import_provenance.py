"""Import provenance — WHEN the source system created a record.

Moved here from `dynamics_migration.py` (2026-09-09) because a second importer
needed it and the D365 module is retiring (roadmap B6). The rules are
unchanged; only the address is. `dynamics_migration` re-exports these names so
its own callers and tombstone tests keep working.

THE ASYMMETRY THIS MODULE EXISTS TO HOLD
----------------------------------------
An IMPORT may backdate `created_at`; nothing else may. A record that already
existed for five years in another system is not new today, and stamping today
on it makes lead ageing, "recently created", every date sort and every
staleness rule wrong for the whole imported book — which is what the org
reported ("for creation date it shows today's date").

A record created in the APP is new, so nothing here is reachable from a create
schema or an API payload: `source_created_at` is a mapped IMPORT field and
appears in no `*Create` model. `tests/test_import_backdating.py` pins that,
because "only the importer may do this" is a rule that decays the moment
somebody adds the field to a form for convenience.
"""

from __future__ import annotations

from datetime import UTC, datetime

#: Column names a CSV export might use for the source creation stamp. Dynamics
#: calls it `createdon`; an Excel round-trip usually turns that into "Created
#: On", and a hand-built sheet often says "created_date".
SOURCE_CREATED_HEADERS = (
    "createdon", "created_on", "created on", "created_date", "created date",
    "created", "createdate", "create_date",
)


def source_created_from_row(row: dict) -> datetime | None:
    """The creation stamp a CSV row carries, under whichever header it used."""
    for key in row:
        if (key or "").strip().lower() in SOURCE_CREATED_HEADERS:
            parsed = parse_source_created(row[key])
            if parsed is not None:
                return parsed
    return None


def parse_source_created(raw: object) -> datetime | None:
    """The source system's creation stamp as an aware UTC datetime, or None.

    Returns None rather than raising: a record with an unreadable date is still
    a record worth importing, and it simply keeps the import timestamp it would
    have had anyway. Refusing the row would trade a wrong date for no data.

    Accepts what the two real sources produce — ISO-8601 from the Dynamics API
    (`2024-03-11T09:15:00Z`, sometimes `+00:00` or with fractional seconds) and
    `YYYY-MM-DD` from a CSV. Ambiguous `d/m/yyyy` orderings are NOT accepted:
    the bulk importer already refuses those for close dates ("a close date
    silently a century out is worse than a refused row") and a creation date is
    no different.

    A FUTURE date is refused too — a record cannot have been created tomorrow,
    so that is an export or parsing error rather than data, and letting it
    through would pin the row to the top of every "newest first" list forever.
    """
    if raw is None:
        return None
    if isinstance(raw, datetime):
        parsed = raw
    else:
        text = str(raw).strip()
        if not text:
            return None
        # `Z` is valid ISO-8601; normalising it keeps this readable across
        # Python versions rather than depending on 3.11+ behaviour.
        text = text.replace("Z", "+00:00")
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            return None
    if parsed.tzinfo is None:
        # A naive stamp is read as UTC: Dynamics exports UTC, and guessing a
        # local zone would shift every imported date by hours.
        parsed = parsed.replace(tzinfo=UTC)
    parsed = parsed.astimezone(UTC)
    if parsed > datetime.now(UTC):
        return None
    return parsed


def apply_source_created(entity: object, when: datetime | None) -> None:
    """Backdate an imported record to when the SOURCE created it.

    Migration authority — the precedent `close_outcome` set: an import
    represents state that already exists elsewhere, so stamping today's date on
    a five-year-old account is not neutral, it is wrong. It made lead ageing,
    "recently created" and every date sort wrong for the whole imported book,
    which is what the org reported ("for creation date it shows today's date").

    `created_at` normally means "when this row entered our system", and that
    fact is NOT lost: the `<entity>.created_via_migration` audit row carries the
    real import moment and `audit_logs` is append-only. Both questions stay
    answerable — the record shows its true age, the trail shows when we got it.
    """
    if when is not None:
        entity.created_at = when
