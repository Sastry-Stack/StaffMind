"""Per-user data access — the pure half.

WHAT THIS MODULE IS
-------------------
Every rule about what a per-user access policy MEANS lives here, and nothing
else does: no database, no Redis, no ORM, no actor. `core/tenant_state.py`
reads the policy and caches it; `services/base.py` turns it into SQL
predicates; this file decides what the values mean. Same split as
`coach_rules` / `DealCoachService` and `contact_relationship_rules` /
`ContactService` — the decisions are testable without standing anything up.

THE TWO LAYERS, AND WHY THEY ARE SEPARATE
-----------------------------------------
    data_scope   organization | own     one answer per person
    region_ids   a set, possibly empty  "one or more regions"

They compose by AND and they are not alternatives. A person may be narrowed to
two regions and still see everyone's records inside them; narrowed to their own
records and still see them across the whole organisation; or both, in which case
they see their own records in two regions. Collapsing these into one enum was
considered and rejected — it would have made "own records in EMEA" unsayable.

EMPTY MEANS ALL
---------------
`region_ids` empty is NOT "no regions". It is "no per-user region restriction",
which hands the decision back to the role, exactly as it worked before this
existed. That is what lets the feature ship without touching a single existing
user: the restriction is something an administrator adds.

The inverse reading — empty means nothing — is already in the codebase once, in
the restricted-partner overlay, where a user flagged as a partner with no
allow-list row sees an empty product and has no way out (CTO-REVIEW-V1 L-3).
Once is enough.

UNRECOGNISED VALUES ARE RESTRICTIVE
-----------------------------------
`data_scope` is a varchar, so a hand-written database value, a renamed scope or
a typo can all produce something this code has never heard of. Such a value
resolves to `own` — the person still sees their own work, and nobody else's.

The alternative, falling back to `organization`, would mean a corrupted or
mistyped policy silently granted the widest access in the product. An access
control that fails open on a value it does not understand is not a control.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from src.core.division import DEFAULT_DIVISION, DIVISIONS, normalize_division

#: The full set of data scopes. Anything outside it resolves to `OWN`.
ORGANIZATION = "organization"
OWN = "own"

DATA_SCOPES: frozenset[str] = frozenset({ORGANIZATION, OWN})


@dataclass(frozen=True, slots=True)
class AccessPolicy:
    """One person's data-access policy. Immutable; built per request."""

    data_scope: str = ORGANIZATION
    region_ids: frozenset[uuid.UUID] = frozenset()
    #: Business division (`core/division.py`). Not a restriction ON TOP of the
    #: others but the partition they all run inside; carried here because it is
    #: resolved, cached and invalidated on exactly the same path.
    division: str = DEFAULT_DIVISION

    @property
    def restricts_to_own(self) -> bool:
        return self.data_scope == OWN

    @property
    def restricts_regions(self) -> bool:
        return bool(self.region_ids)

    @property
    def is_unrestricted(self) -> bool:
        """True when this policy adds nothing to what the role already decides.

        The common case by a wide margin, and worth being able to ask directly:
        it is what every pre-existing user holds.
        """
        return not self.restricts_to_own and not self.restricts_regions


#: What every user holds until an administrator says otherwise.
UNRESTRICTED = AccessPolicy()


def normalize_scope(value: str | None) -> str:
    """Coerce a stored `data_scope` to a value this code understands.

    `None` means the column was never set — a row written before this feature
    existed — and is the unrestricted default. Anything else unrecognised is a
    value somebody wrote by hand, and resolves restrictively. See the module
    docstring for why those two cases answer differently.
    """
    if value is None:
        return ORGANIZATION
    value = value.strip().lower()
    if value in DATA_SCOPES:
        return value
    return OWN


def effective_region_ids(
    policy: AccessPolicy, home_region_id: uuid.UUID | None
) -> frozenset[uuid.UUID]:
    """The regions a scoped read may return rows from.

    An explicit per-user grant wins. With no grant this falls back to the
    person's HOME region (`users.region_id`), which is what the role-driven
    region scope has always used — so a `pre_sales` user with no per-user policy
    behaves exactly as they did before this module existed.

    Returns an empty set only when there is no grant AND no home region, which
    the schema does not currently allow (`users.region_id` is NOT NULL). Callers
    must still treat an empty set as "match nothing" rather than "match
    everything": the one place this is applied already fails closed, and a
    nullable home region later must not silently turn into org-wide access.
    """
    if policy.region_ids:
        return policy.region_ids
    if home_region_id is None:
        return frozenset()
    return frozenset({home_region_id})


def serialize(policy: AccessPolicy) -> str:
    """Encode for the cache. `own|<uuid>,<uuid>` — sorted, so the same policy
    always produces the same string and a cache entry cannot be missed because
    a set iterated in a different order."""
    regions = ",".join(sorted(str(r) for r in policy.region_ids))
    return f"{policy.data_scope}|{regions}|{policy.division}"


def deserialize(raw: str | None) -> AccessPolicy | None:
    """Decode a cached policy, or None when it cannot be read.

    None means "ask the database" — never "unrestricted". A malformed entry is
    treated as absent rather than guessed at, because the only two things it
    could be guessed into are a lockout or a grant.
    """
    if raw is None:
        return None
    # Three fields since 0098. An entry written before divisions existed has
    # two and is treated as ABSENT (re-read from the database), not guessed to
    # be Services — a guess would mis-file a Staffing user for a whole TTL.
    parts = raw.split("|")
    if len(parts) != 3:
        return None
    scope, regions, division = parts
    if division not in DIVISIONS:
        return None
    try:
        ids = frozenset(
            uuid.UUID(part) for part in regions.split(",") if part
        )
    except ValueError:
        return None
    return AccessPolicy(
        data_scope=normalize_scope(scope),
        region_ids=ids,
        division=normalize_division(division),
    )
