
from __future__ import annotations

import uuid
from dataclasses import dataclass

from src.core.division import DEFAULT_DIVISION, DIVISIONS, normalize_division

ORGANIZATION = "organization"
OWN = "own"

DATA_SCOPES: frozenset[str] = frozenset({ORGANIZATION, OWN})


@dataclass(frozen=True, slots=True)
class AccessPolicy:

    data_scope: str = ORGANIZATION
    region_ids: frozenset[uuid.UUID] = frozenset()
    division: str = DEFAULT_DIVISION

    @property
    def restricts_to_own(self) -> bool:
        return self.data_scope == OWN

    @property
    def restricts_regions(self) -> bool:
        return bool(self.region_ids)

    @property
    def is_unrestricted(self) -> bool:
        return not self.restricts_to_own and not self.restricts_regions


UNRESTRICTED = AccessPolicy()


def normalize_scope(value: str | None) -> str:
    if value is None:
        return ORGANIZATION
    value = value.strip().lower()
    if value in DATA_SCOPES:
        return value
    return OWN


def effective_region_ids(
    policy: AccessPolicy, home_region_id: uuid.UUID | None
) -> frozenset[uuid.UUID]:
    if policy.region_ids:
        return policy.region_ids
    if home_region_id is None:
        return frozenset()
    return frozenset({home_region_id})


def serialize(policy: AccessPolicy) -> str:
    regions = ",".join(sorted(str(r) for r in policy.region_ids))
    return f"{policy.data_scope}|{regions}|{policy.division}"


def deserialize(raw: str | None) -> AccessPolicy | None:
    if raw is None:
        return None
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
