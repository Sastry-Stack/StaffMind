
from __future__ import annotations

import re
from pathlib import Path

import pytest

from src.services.base import (
    CATALOG_CREATE_ROLES,
    CONTACT_WRITE_ROLES,
    DELETE_ROLES,
    LEAD_OWNER_ROLES,
    LEAD_WRITE_ROLES,
    OPPORTUNITY_OWNER_ROLES,
    PIPELINE_WRITE_ROLES,
    REGION_SCOPED_ROLES,
)

_ROLES_TS = Path(__file__).resolve().parents[2] / "frontend" / "src" / "lib" / "roles.ts"


def _parse_ts_array(name: str, source: str) -> set[str]:
    match = re.search(
        rf"export const {re.escape(name)}\s*=\s*\[(.*?)\]\s*as const;",
        source,
        re.DOTALL,
    )
    if match is None:
        raise AssertionError(
            f"{name} is not defined in {_ROLES_TS.name}. If it was renamed or "
            "removed, this mirror test must be updated with it."
        )
    body = match.group(1)
    roles = set(re.findall(r"'([a-z_]+)'", body))
    for spread in re.findall(r"\.\.\.([A-Z_]+)", body):
        roles |= _parse_ts_array(spread, source)
    return roles


@pytest.fixture(scope="module")
def ts_source() -> str:
    if not _ROLES_TS.parents[2].exists():
        pytest.skip(
            "no frontend/ tree in this environment (backend-only container); "
            "the mirror is checked in CI, which checks out the full repo"
        )
    assert _ROLES_TS.exists(), (
        f"{_ROLES_TS} is missing while frontend/ exists — the RBAC mirror was "
        "moved or renamed and this guard must be pointed at its new home."
    )
    return _ROLES_TS.read_text(encoding="utf-8")


_SERVICE_ACTORS = {"delivery_pmo_system"}


@pytest.mark.parametrize(
    ("ts_name", "backend"),
    [
        ("REGION_SCOPED_ROLES", REGION_SCOPED_ROLES),
        ("CATALOG_CREATE_ROLES", CATALOG_CREATE_ROLES),
        ("PIPELINE_WRITE_ROLES", PIPELINE_WRITE_ROLES),
        ("LEAD_WRITE_ROLES", LEAD_WRITE_ROLES),
        ("CONTACT_WRITE_ROLES", CONTACT_WRITE_ROLES),
        ("MANAGER_PLUS_ROLES", DELETE_ROLES),
        ("OPPORTUNITY_OWNER_ROLES", OPPORTUNITY_OWNER_ROLES),
        ("LEAD_OWNER_ROLES", LEAD_OWNER_ROLES),
    ],
)
def test_frontend_mirror_matches_backend(
    ts_name: str, backend: object, ts_source: str
) -> None:
    frontend = _parse_ts_array(ts_name, ts_source)
    expected = set(backend) - _SERVICE_ACTORS  # type: ignore[arg-type]
    assert frontend == expected, (
        f"{ts_name} in roles.ts has drifted from the backend.\n"
        f"  only in frontend: {sorted(frontend - expected)}\n"
        f"  only in backend : {sorted(expected - frontend)}"
    )


def test_region_scoped_roles_do_not_silently_regain_members(ts_source: str) -> None:
    scoped = _parse_ts_array("REGION_SCOPED_ROLES", ts_source)
    assert "sales_rep" not in scoped
    assert "sales_manager" not in scoped
    assert scoped == {"pre_sales", "restricted_partner"}


_ROLE_GATES_TS = _ROLES_TS.parent / "roleGates.ts"


def test_research_spend_roles_mirror_the_ledger_gate(ts_source: str) -> None:
    from src.services.research_ledger_service import MONEY_ROLES

    match = re.search(
        r"export const RESEARCH_SPEND_ROLES(?::\s*string\[\])?\s*=\s*\[(.*?)\]",
        _ROLE_GATES_TS.read_text(encoding="utf-8"),
        re.DOTALL,
    )
    assert match is not None, "RESEARCH_SPEND_ROLES is not defined in roleGates.ts"
    frontend = set(re.findall(r"'([a-z_]+)'", match.group(1)))
    assert frontend == set(MONEY_ROLES) - _SERVICE_ACTORS, (
        f"RESEARCH_SPEND_ROLES drifted from MONEY_ROLES.\n"
        f"  only in frontend: {sorted(frontend - set(MONEY_ROLES))}\n"
        f"  only in backend : {sorted(set(MONEY_ROLES) - _SERVICE_ACTORS - frontend)}"
    )
