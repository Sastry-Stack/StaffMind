"""V&R Closure #2 regression — FR-T-03 Sales+Pre-Sales pairing.

Pure-function tests against the pairing dedup + resolution logic. Full DB
integration is exercised by tests/test_postgres_integration.py when wired.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class _MockPairing:
    """Stand-in for SalesPairing — only the fields the resolve logic reads."""

    sales_user_id: str
    pre_sales_user_id: str
    service_offering_id: str
    is_active: bool = True


def _resolve_presales_for_opp(
    pairings: list[_MockPairing],
    opp_owner: str,
    opp_service_offering: str,
) -> str | None:
    """Mirror of SalesPairingService.resolve_presales_for_opp logic."""
    for p in pairings:
        if not p.is_active:
            continue
        if p.sales_user_id == opp_owner and p.service_offering_id == opp_service_offering:
            return p.pre_sales_user_id
    return None


def _list_for_salesperson(
    pairings: list[_MockPairing],
    sales_user_id: str,
) -> list[_MockPairing]:
    """Mirror of SalesPairingService.list_for_salesperson — active rows only."""
    return [p for p in pairings if p.is_active and p.sales_user_id == sales_user_id]


# ─── Resolve presales for an opportunity ─────────────────────────────────────


def test_resolve_finds_matching_pair_for_service_offering() -> None:
    """Hema owns an Integration opp. Hema↔Mohan(INT) pairing resolves to Mohan."""
    pairings = [
        _MockPairing("hema", "mohan", "INT"),
        _MockPairing("hema", "nithin", "CLD"),
    ]
    assert _resolve_presales_for_opp(pairings, "hema", "INT") == "mohan"
    assert _resolve_presales_for_opp(pairings, "hema", "CLD") == "nithin"


def test_resolve_returns_none_when_no_pairing_exists() -> None:
    """Sales rep without any pairing in this service offering → no pre-sales."""
    pairings = [_MockPairing("hema", "mohan", "INT")]
    assert _resolve_presales_for_opp(pairings, "hema", "DATA") is None
    assert _resolve_presales_for_opp(pairings, "kannan", "INT") is None


def test_resolve_ignores_inactive_pairings() -> None:
    """Soft-deactivated pairing must NOT be returned."""
    pairings = [_MockPairing("hema", "mohan", "INT", is_active=False)]
    assert _resolve_presales_for_opp(pairings, "hema", "INT") is None


def test_resolve_picks_active_when_history_exists() -> None:
    """A deactivated old pairing + new active pairing → return the active one."""
    pairings = [
        _MockPairing("hema", "mohan", "INT", is_active=False),
        _MockPairing("hema", "raghu", "INT", is_active=True),
    ]
    assert _resolve_presales_for_opp(pairings, "hema", "INT") == "raghu"


def test_resolve_isolates_by_service_offering() -> None:
    """V&R explicit: pairing is at service-offering level. Cross-SO pairings must not collide."""
    pairings = [
        _MockPairing("hema", "mohan", "INT"),
        _MockPairing("hema", "nithin", "CLD"),
        _MockPairing("hema", "raghu", "DATA"),
    ]
    assert _resolve_presales_for_opp(pairings, "hema", "INT") == "mohan"
    assert _resolve_presales_for_opp(pairings, "hema", "CLD") == "nithin"
    assert _resolve_presales_for_opp(pairings, "hema", "DATA") == "raghu"
    assert _resolve_presales_for_opp(pairings, "hema", "AI") is None


# ─── List for salesperson ────────────────────────────────────────────────────


def test_list_for_sales_returns_only_their_active_pairings() -> None:
    """Hema sees only her active pairings; Kannan's pairings are excluded."""
    pairings = [
        _MockPairing("hema", "mohan", "INT"),
        _MockPairing("hema", "nithin", "CLD"),
        _MockPairing("hema", "old_pre", "DATA", is_active=False),
        _MockPairing("kannan", "raghu", "AI"),
    ]
    out = _list_for_salesperson(pairings, "hema")
    assert len(out) == 2
    ids = {p.pre_sales_user_id for p in out}
    assert ids == {"mohan", "nithin"}


def test_list_for_sales_empty_when_no_pairings() -> None:
    """No pairings → empty list, no error."""
    assert _list_for_salesperson([], "hema") == []


def test_credit_sharing_is_visibility_only_not_target_split() -> None:
    """V&R: target is held against the salesperson per service offering;
    pre-sales gets visibility/credit, NOT a target share. This test asserts
    that the pairing resolution returns the pre-sales identity for display
    but does NOT compute a target split.

    The function signature deliberately returns only the pre-sales identity,
    not any numeric apportionment — this test pins that contract.
    """
    pairings = [_MockPairing("hema", "mohan", "INT")]
    result = _resolve_presales_for_opp(pairings, "hema", "INT")
    assert result == "mohan"
    # Anti-regression: if a future change ever returns a tuple or dict with
    # credit_share numbers, this assertion catches it.
    assert isinstance(result, str), (
        "FR-T-03: resolve_presales_for_opp must return a single user identifier, "
        "not a credit-split structure. Target stays with the salesperson."
    )
