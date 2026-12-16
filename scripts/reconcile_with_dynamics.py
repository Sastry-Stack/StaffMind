#!/usr/bin/env python3
# OPERATOR-ONLY: cross-tenant script. This script iterates Account /
# Opportunity rows WITHOUT an actor context — there is no per-request
# Iron Rule 4 scope check. It is intended to be run by an SRE/ops
# operator on the host (or via Celery beat as a service-level job) to
# detect cross-system drift during the cut-over window. DO NOT expose
# this entrypoint through any HTTP route.
"""Parallel-run reconciliation — R-03 mitigation.

V&R §18 / R-03 — "Risk: data migration from Dynamics 365 leaves gaps or
divergence in the first weeks of cut-over."

OPERATOR-ONLY / CROSS-TENANT. This script has no actor context; it
queries every Account and Opportunity row in the StaffMind database against
the last-24h change-feed in Dynamics 365 OData and emits a variance
report. It is a back-office reconciliation job, not a tenant-facing
endpoint. Iron Rule 4 (tenancy + region + restricted-partner) does NOT
apply — the operator running the job has implicit super-admin authority
over the database. The script must therefore be run only by ops/SRE on
the host (Celery beat or cron) and never wired into any HTTP route.

Mitigation: nightly script that pulls the last 24h of changes from
Dynamics 365 OData and compares them against the equivalent rows in the
StaffMind. Emits a variance report:

  - rows_present_in_both_matching
  - rows_present_in_both_divergent  (with diff fields)
  - rows_only_in_dynamics            (StaffMind missed an event)
  - rows_only_in_staffmind                 (StaffMind created data Dynamics doesn't have — expected for new leads)

Run nightly via Celery beat OR cron on the host:
  python3 scripts/reconcile_with_dynamics.py --window-hours=24

Output: prints summary table; writes machine-readable JSON to
  evidence/reconciliation/<isodate>.json

Iron Rule 8: this is read-only against both systems; degraded-mode if
Dynamics is unreachable (records the attempt and exits non-zero so a
monitor alerts).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from src.core.config import get_settings  # noqa: E402
from src.db.session import get_session_factory  # noqa: E402
from src.integrations.dynamics_odata import (  # noqa: E402
    fetch_recent_accounts,
    fetch_recent_opportunities,
)
from src.models.account import Account  # noqa: E402
from src.models.opportunity import Opportunity  # noqa: E402
from sqlalchemy import select  # noqa: E402


EVIDENCE_DIR = REPO_ROOT / "evidence" / "reconciliation"


async def _staffmind_rows_by_external_id(session, model, since: datetime):
    """Pull every StaffMind row whose updated_at >= `since`. Returns
    dict keyed by the external_id column (mirroring Dynamics)."""
    rows = (await session.execute(
        select(model).where(model.updated_at >= since)
    )).scalars().all()
    return {getattr(r, "external_id", None) or str(r.id): r for r in rows}


def _diff_account(staffmind: Account, dyn: dict) -> dict:
    """Return diff dict only for fields that differ. Empty = matched."""
    diff: dict = {}
    # Plain-scalar fields that map 1:1.
    for field, dyn_key in [
        ("name", "name"),
        ("country", "country"),
        ("industry", "industry"),
        ("employee_count", "employee_count"),
    ]:
        staffmind_val = getattr(staffmind, field, None)
        dyn_val = dyn.get(dyn_key)
        if staffmind_val != dyn_val and not (staffmind_val is None and dyn_val is None):
            diff[field] = {"staffmind": staffmind_val, "dynamics": dyn_val}

    # revenue_band is an enum on the StaffMind side; compare by .value.
    staffmind_rb = getattr(staffmind, "revenue_band", None)
    staffmind_rb_val = staffmind_rb.value if staffmind_rb is not None else None
    dyn_rb = dyn.get("revenue_band")
    if staffmind_rb_val != dyn_rb and not (staffmind_rb_val is None and dyn_rb is None):
        diff["revenue_band"] = {"staffmind": staffmind_rb_val, "dynamics": dyn_rb}

    # owner mapping: only diff when Dynamics actually carries an owner.
    # We compare stringified UUIDs; Dynamics may emit either the systemuserid
    # or the systemuser-email — caller is expected to have normalised to one.
    if "owner_user_id" in dyn and dyn.get("owner_user_id") is not None:
        staffmind_owner = getattr(staffmind, "owner_user_id", None)
        staffmind_owner_str = str(staffmind_owner) if staffmind_owner is not None else None
        dyn_owner = dyn.get("owner_user_id")
        if staffmind_owner_str != dyn_owner:
            diff["owner_user_id"] = {"staffmind": staffmind_owner_str, "dynamics": dyn_owner}
    return diff


def _diff_opportunity(staffmind: Opportunity, dyn: dict) -> dict:
    """Return diff dict for opportunity fields that diverge. Empty = matched.

    Covers: name, tcv_amount, tcv_currency, stage, close_outcome,
    expected_close_date, owner_user_id (when Dynamics emits it).
    """
    diff: dict = {}
    # Plain scalar fields.
    for field, dyn_key in [
        ("name", "name"),
        ("tcv_currency", "tcv_currency"),
    ]:
        staffmind_val = getattr(staffmind, field, None)
        dyn_val = dyn.get(dyn_key)
        if staffmind_val != dyn_val and not (staffmind_val is None and dyn_val is None):
            diff[field] = {"staffmind": staffmind_val, "dynamics": dyn_val}

    # tcv_amount — Decimal vs. float/str. Normalise both to string.
    staffmind_tcv = str(staffmind.tcv_amount) if staffmind.tcv_amount is not None else None
    dyn_tcv = dyn.get("tcv_amount") if "tcv_amount" in dyn else dyn.get("tcv")
    dyn_tcv = str(dyn_tcv) if dyn_tcv is not None else None
    if staffmind_tcv != dyn_tcv and not (staffmind_tcv is None and dyn_tcv is None):
        diff["tcv_amount"] = {"staffmind": staffmind_tcv, "dynamics": dyn_tcv}

    # Enum fields compared by .value.
    for field, dyn_key in [
        ("stage", "stage"),
        ("close_outcome", "close_outcome"),
    ]:
        staffmind_enum = getattr(staffmind, field, None)
        staffmind_val = staffmind_enum.value if staffmind_enum is not None else None
        dyn_val = dyn.get(dyn_key)
        if staffmind_val != dyn_val and not (staffmind_val is None and dyn_val is None):
            diff[field] = {"staffmind": staffmind_val, "dynamics": dyn_val}

    # Date fields — compare ISO strings.
    staffmind_ecd = getattr(staffmind, "expected_close_date", None)
    staffmind_ecd_str = staffmind_ecd.isoformat() if staffmind_ecd is not None else None
    dyn_ecd = dyn.get("expected_close_date")
    if staffmind_ecd_str != dyn_ecd and not (staffmind_ecd_str is None and dyn_ecd is None):
        diff["expected_close_date"] = {"staffmind": staffmind_ecd_str, "dynamics": dyn_ecd}

    # Owner mapping — only when Dynamics carries one.
    if "owner_user_id" in dyn and dyn.get("owner_user_id") is not None:
        staffmind_owner = getattr(staffmind, "owner_user_id", None)
        staffmind_owner_str = str(staffmind_owner) if staffmind_owner is not None else None
        dyn_owner = dyn.get("owner_user_id")
        if staffmind_owner_str != dyn_owner:
            diff["owner_user_id"] = {"staffmind": staffmind_owner_str, "dynamics": dyn_owner}

    return diff


async def _reconcile(window_hours: int) -> dict:
    settings = get_settings()
    since = datetime.now(timezone.utc) - timedelta(hours=window_hours)

    # Pull recent changes from both sides.
    try:
        dyn_accounts = await fetch_recent_accounts(since=since)
        dyn_opps = await fetch_recent_opportunities(since=since)
    except Exception as exc:
        return {
            "status": "degraded",
            "error": f"Dynamics fetch failed: {exc}",
            "since": since.isoformat(),
        }

    factory = get_session_factory()
    async with factory() as session:
        staffmind_accounts = await _staffmind_rows_by_external_id(session, Account, since)
        staffmind_opps = await _staffmind_rows_by_external_id(session, Opportunity, since)

    # Reconcile accounts.
    dyn_acc_by_id = {a["external_id"]: a for a in dyn_accounts}
    acc_matching, acc_divergent, acc_only_dyn, acc_only_staffmind = [], [], [], []
    for ext_id, dyn in dyn_acc_by_id.items():
        staffmind = staffmind_accounts.get(ext_id)
        if staffmind is None:
            acc_only_dyn.append({"external_id": ext_id, "name": dyn.get("name")})
        else:
            d = _diff_account(staffmind, dyn)
            if d:
                acc_divergent.append({"external_id": ext_id, "diff": d})
            else:
                acc_matching.append(ext_id)
    for ext_id in staffmind_accounts.keys() - dyn_acc_by_id.keys():
        acc_only_staffmind.append({"external_id": ext_id,
                              "name": staffmind_accounts[ext_id].name})

    # Reconcile opps — full field-level diff via _diff_opportunity.
    dyn_opp_by_id = {o["external_id"]: o for o in dyn_opps}
    opp_matching, opp_divergent, opp_only_dyn, opp_only_staffmind = [], [], [], []
    for ext_id, dyn in dyn_opp_by_id.items():
        staffmind = staffmind_opps.get(ext_id)
        if staffmind is None:
            opp_only_dyn.append({"external_id": ext_id, "name": dyn.get("name")})
            continue
        d = _diff_opportunity(staffmind, dyn)
        if d:
            opp_divergent.append({"external_id": ext_id, "diff": d})
        else:
            opp_matching.append(ext_id)
    for ext_id in staffmind_opps.keys() - dyn_opp_by_id.keys():
        opp_only_staffmind.append({"external_id": ext_id, "name": staffmind_opps[ext_id].name})

    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "window_hours": window_hours,
        "since": since.isoformat(),
        "accounts": {
            "matching": len(acc_matching),
            "divergent": acc_divergent,
            "only_in_dynamics": acc_only_dyn,
            "only_in_staffmind": acc_only_staffmind,
        },
        "opportunities": {
            "matching": len(opp_matching),
            "divergent": opp_divergent,
            "only_in_dynamics": opp_only_dyn,
            "only_in_staffmind": opp_only_staffmind,
        },
    }
    return report


def _print_summary(report: dict) -> None:
    print("=" * 72)
    print(" Dynamics ↔ StaffMind reconciliation report (R-03 mitigation)")
    print(f" Generated:   {report.get('generated_at')}")
    print(f" Window:      {report.get('window_hours')} hours")
    print("=" * 72)
    if report.get("status") == "degraded":
        print(f" ⚠️  DEGRADED:  {report.get('error')}")
        return
    for entity in ("accounts", "opportunities"):
        e = report[entity]
        print(f"\n  {entity}:")
        print(f"    ✅ matching:           {e['matching']}")
        print(f"    🟡 divergent:          {len(e['divergent'])}")
        print(f"    🔵 only in Dynamics:   {len(e['only_in_dynamics'])}")
        print(f"    🟣 only in StaffMind:        {len(e['only_in_staffmind'])}")
    if report["accounts"]["divergent"] or report["opportunities"]["divergent"]:
        print("\n  ⚠️  DIVERGENCES need review — see JSON for details.")


async def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--window-hours", type=int, default=24)
    p.add_argument("--json-only", action="store_true",
                   help="Suppress summary, print only the JSON report")
    args = p.parse_args()

    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    report = await _reconcile(args.window_hours)

    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H%M%SZ")
    out_file = EVIDENCE_DIR / f"reconciliation-{ts}.json"
    out_file.write_text(json.dumps(report, indent=2))

    if not args.json_only:
        _print_summary(report)
        print(f"\n  📄 Wrote {out_file}")
    else:
        print(json.dumps(report, indent=2))

    if report.get("status") == "degraded":
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
