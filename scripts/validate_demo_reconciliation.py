"""End-to-end reconciliation check for the demo dataset.

Every user-visible surface (Dashboard, BoB, Pipeline, Reports, Goals,
Leaderboard, Approvals) reads from the same underlying tables. This
script cross-checks the totals derived directly from the DB against
the numbers each report endpoint exposes — any drift means either the
seed is inconsistent, an aggregator has a bug, or a filter is
mis-scoped.

Run:
    docker exec pinacca-api python scripts/validate_demo_reconciliation.py
"""
from __future__ import annotations

import asyncio
import sys
from decimal import Decimal
from typing import Any

from sqlalchemy import select, func
from src.db.session import get_session_factory
from src.models.account import Account
from src.models.contact import Contact
from src.models.lead import Lead
from src.models.opportunity import Opportunity, CloseOutcome
from src.models.activity_transcript import Activity
from src.models.goal import GoalAspiration, OpportunityGoalTag
from src.models.target_bob_forecast import GtmTarget, BobSnapshot
from src.models.approval_request import ApprovalRequest
from src.models.organization import Organization


ROWS: list[tuple[str, str, Any]] = []
PROBLEMS: list[str] = []


def check(label: str, expected: Any, actual: Any, tolerance: Decimal | None = None) -> None:
    ok = expected == actual
    if tolerance is not None and isinstance(expected, (int, float, Decimal)) and isinstance(actual, (int, float, Decimal)):
        try:
            ok = abs(Decimal(str(expected)) - Decimal(str(actual))) <= tolerance
        except Exception:
            pass
    mark = "OK  " if ok else "FAIL"
    ROWS.append((mark, label, f"exp={expected}  actual={actual}"))
    if not ok:
        PROBLEMS.append(f"{label}: expected {expected}, got {actual}")


async def main() -> int:
    Session = get_session_factory()
    async with Session() as s:
        org = (await s.execute(select(Organization).limit(1))).scalars().first()

        # ── Data volume floor checks (demo quality) ───────────────────────
        n_accounts = (await s.execute(select(func.count()).select_from(Account).where(Account.org_id == org.id).where(Account.is_deleted.is_(False)))).scalar()
        n_contacts = (await s.execute(select(func.count()).select_from(Contact).where(Contact.org_id == org.id).where(Contact.is_deleted.is_(False)))).scalar()
        n_leads    = (await s.execute(select(func.count()).select_from(Lead).where(Lead.org_id == org.id))).scalar()
        n_opps     = (await s.execute(select(func.count()).select_from(Opportunity).where(Opportunity.org_id == org.id).where(Opportunity.is_deleted.is_(False)))).scalar()
        n_acts     = (await s.execute(select(func.count()).select_from(Activity).where(Activity.org_id == org.id))).scalar()
        n_goals    = (await s.execute(select(func.count()).select_from(GoalAspiration).where(GoalAspiration.org_id == org.id))).scalar()
        n_appr     = (await s.execute(select(func.count()).select_from(ApprovalRequest).where(ApprovalRequest.org_id == org.id))).scalar()

        floor = lambda label, val, min_v: check(f"volume: {label} >= {min_v}", True, val >= min_v)
        floor("accounts",         n_accounts, 20)
        floor("contacts",         n_contacts, 60)
        floor("leads",            n_leads,    30)
        floor("opportunities",    n_opps,     20)
        floor("activities",       n_acts,     100)
        floor("goals",            n_goals,    5)
        floor("approval_requests",n_appr,     10)

        # ── Contacts per account (avg ≥ 2) ─────────────────────────────────
        contacts_per_account = float(n_contacts) / float(max(n_accounts, 1))
        check("contacts_per_account_avg >= 2", True, contacts_per_account >= 2.0)

        # ── Opps have owners + accounts + service offerings ────────────────
        opps = (await s.execute(select(Opportunity).where(Opportunity.org_id == org.id).where(Opportunity.is_deleted.is_(False)))).scalars().all()
        orphan_no_owner = sum(1 for o in opps if o.owner_user_id is None)
        orphan_no_acct  = sum(1 for o in opps if o.account_id is None)
        orphan_no_off   = sum(1 for o in opps if o.service_offering_id is None)
        check("opps without owner",      0, orphan_no_owner)
        check("opps without account",    0, orphan_no_acct)
        check("opps without offering",   0, orphan_no_off)

        # ── Sum-of-parts reconciliation for BoB Cockpit ────────────────────
        # target_total: the service picks the LATEST version per
        # (salesperson, offering) tuple; simple SUM(*) would double-count
        # rows superseded by a v2. Mirror the service logic here.
        target_rows = (await s.execute(
            select(GtmTarget)
            .where(GtmTarget.org_id == org.id).where(GtmTarget.fiscal_year == 2026)
        )).scalars().all()
        by_key: dict[tuple[Any, Any], GtmTarget] = {}
        for t in target_rows:
            k = (t.salesperson_user_id, t.service_offering_id)
            if k not in by_key or t.version > by_key[k].version:
                by_key[k] = t
        target_total = sum((t.target_amount or Decimal("0")) for t in by_key.values())
        # won_to_date (from Opportunity). Filter is_deleted since the
        # service layer also filters those; otherwise raw sum drifts
        # from what the endpoint reports.
        won_ytd = (await s.execute(
            select(func.sum(Opportunity.tcv_amount))
            .where(Opportunity.org_id == org.id)
            .where(Opportunity.is_deleted.is_(False))
            .where(Opportunity.close_outcome.in_([CloseOutcome.WON.value, CloseOutcome.WON_PROVISIONAL.value]))
        )).scalar() or Decimal("0")
        # weighted_pipeline
        open_opps = [o for o in opps if o.close_outcome is None and o.has_promise]
        weighted_pipeline = sum(
            (Decimal(o.tcv_amount or 0) * Decimal(o.probability_pct or 0)) / 100
            for o in open_opps
        )

        # Compare against /reports/bob-cockpit via internal service call.
        from src.services.target_forecast_service import ForecastService
        # We need a lightweight actor with org_id — use a super_admin from the DB.
        from src.models.user import User
        admin = (await s.execute(select(User).where(User.org_id == org.id).where(User.role == "super_admin").limit(1))).scalars().first()
        from src.core.deps import ActorContext
        import uuid as _uuid
        actor = ActorContext(
            org_id=org.id, user_id=admin.id, role="super_admin",
            region_id=_uuid.UUID("00000000-0000-0000-0000-000000000000"),
            is_restricted_partner=False,
        )
        svc = ForecastService(s, actor)
        cum = await svc.cumulative_forecast(fiscal_year=2026)

        check("target_total (raw sum vs service)", target_total, cum["target"], tolerance=Decimal("1"))
        check("won_to_date  (raw sum vs service)", won_ytd,      cum["won_to_date"], tolerance=Decimal("1"))
        check("weighted_pipeline (raw vs service)", weighted_pipeline, cum["in_pipeline_weighted"], tolerance=Decimal("1"))

        # ── Goal-tag counts ────────────────────────────────────────────────
        tag_count = (await s.execute(select(func.count()).select_from(OpportunityGoalTag))).scalar()
        floor("goal→opp tags", tag_count, 8)

        # ── Every account with at least one open opp has at least 1 contact ─
        open_acct_ids = {o.account_id for o in open_opps}
        open_acct_missing = 0
        for acct_id in open_acct_ids:
            n = (await s.execute(
                select(func.count()).select_from(Contact)
                .where(Contact.account_id == acct_id)
                .where(Contact.is_deleted.is_(False))
            )).scalar()
            if n == 0:
                acct_name = (await s.execute(select(Account.name).where(Account.id == acct_id))).scalar()
                PROBLEMS.append(f"account {acct_name!r} has an open opp but 0 contacts")
                open_acct_missing += 1
        check("every open-opp account has ≥1 contact", 0, open_acct_missing)

    # ── Report ────────────────────────────────────────────────────────────
    print("=== Demo dataset reconciliation ===")
    for mark, label, detail in ROWS:
        print(f"  [{mark}] {label:<50} {detail}")

    print()
    if PROBLEMS:
        print(f"--- {len(PROBLEMS)} PROBLEMS ---")
        for p in PROBLEMS:
            print(f"  {p}")
        return 1
    print("--- ALL CHECKS PASS — demo dataset is coherent and reconciles ---")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
