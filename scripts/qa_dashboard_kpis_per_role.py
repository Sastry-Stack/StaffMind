"""Per-role KPI strip diagnostic.

Log in as each seeded role and compute the 4 dashboard KPI cards each
user would see (Pipeline / Quota / Active Deals / At-Risk). The exact
math mirrors Dashboard.tsx so drift between backend + frontend is
visible here.

Prints a row per role with $ figures. Any $0 or 0-count column that
would surface on-screen is called out at the end.
"""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request
from decimal import Decimal

B = "http://localhost:8700/api/v1"

# (label, email, expected_bucket)
ROLES = [
    ("super_admin",         "super.admin.dev@pinacca.com",       "revops"),
    ("org_admin",           "org.admin.dev@pinacca.com",         "revops"),
    ("exec",                "exec.dev@pinacca.com",              "ceo"),
    ("sales_manager",       "sales.manager.dev@pinacca.com",     "manager"),
    ("sales_ops",           "sales.ops.dev@pinacca.com",         "revops"),
    ("marketing_lead",      "marketing.lead.dev@pinacca.com",    "manager"),
    ("pre_sales",           "pre.sales.dev@pinacca.com",         "ae"),
    ("sales_rep",           "sales.rep.dev@pinacca.com",         "ae"),
    ("delivery_pmo_user",   "delivery.pmo.user.dev@pinacca.com", "manager"),
    ("restricted_partner",  "restricted.partner.dev@pinacca.com","ae"),
]

REPORT_VIEWERS = {"sales_manager", "sales_ops", "marketing_lead", "exec",
                  "org_admin", "super_admin", "delivery_pmo_user"}


def login(email: str) -> tuple[str | None, str | None]:
    body = json.dumps({"email": email, "password": "dev"}).encode()
    req = urllib.request.Request(
        f"{B}/auth/local-login", data=body,
        headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            payload = json.loads(resp.read())
            return payload.get("access_token"), None
    except urllib.error.HTTPError as e:
        try:
            return None, json.loads(e.read()).get("detail", "?")
        except Exception:
            return None, f"HTTP {e.code}"


def me(token: str) -> dict | None:
    req = urllib.request.Request(f"{B}/auth/me", headers={"Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError:
        return None


def call(path: str, token: str):
    req = urllib.request.Request(f"{B}{path}", headers={"Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as e:
        return e.code, None


def num(v) -> float:
    if v is None:
        return 0.0
    try:
        return float(v)
    except Exception:
        return 0.0


def money(v: float) -> str:
    return f"${v:>13,.0f}"


PROBLEMS: list[str] = []


def check(role: str, kpi: str, value, allow_zero: bool = False, empty_label: str | None = None) -> None:
    if isinstance(value, (int, float, Decimal)) and float(value) == 0 and not allow_zero:
        PROBLEMS.append(f"  {role:<20}  {kpi:<18}  {empty_label or 'shows 0'}")


def main() -> int:
    print(f"{'Role':<20}  {'Pipeline':<14}  {'Quota':<14}  {'Achieved':<14}  {'Deals':<6}  {'WinRate':<8}  {'AtRisk':<6}")
    print("-" * 100)
    for role, email, bucket in ROLES:
        tok, err = login(email)
        if not tok:
            print(f"{role:<20}  LOGIN FAILED  ({err})")
            continue
        user = me(tok) or {}
        my_uid = user.get("id")

        if role in REPORT_VIEWERS:
            code, payload = call("/reports/sales-leader-dashboard?fiscal_year=2026&quarter=3", tok)
            if code != 200 or not isinstance(payload, dict):
                print(f"{role:<20}  dashboard {code}")
                continue
            pipeline  = num(payload.get("pipeline_total"))
            quota     = num(payload.get("target_total"))
            achieved  = num(payload.get("achieved_total"))
            deals     = int(payload.get("total_open_opportunities") or 0)
            win_rate  = num(payload.get("win_rate"))
            at_risk   = len(payload.get("at_risk", []) or [])
        else:
            # Synthesize like Dashboard.tsx does for AE-bucket roles.
            # sales_rep filters to owned opps; pre_sales / restricted_partner
            # keep the (already-scoped) region view.
            code_o, opps = call("/opportunities?page_size=200", tok)
            code_t, targets = call("/targets?fiscal_year=2026", tok)
            items_all = (opps or {}).get("items", []) if isinstance(opps, dict) else []
            items = ([o for o in items_all if o.get("owner_user_id") == my_uid]
                     if role == "sales_rep" else items_all)
            open_opps = [o for o in items if not o.get("close_outcome")]
            won_opps  = [o for o in items if o.get("close_outcome") in ("won", "won_provisional")]
            lost_opps = [o for o in items if o.get("close_outcome") == "lost"]
            pipeline  = sum(num(o.get("tcv_amount")) for o in open_opps)
            achieved  = sum(num(o.get("tcv_amount")) for o in won_opps)
            # Filter targets to just this user's own.
            my_targets = [t for t in (targets or []) if t.get("salesperson_user_id") == my_uid]
            quota = sum(num(t.get("target_amount")) for t in my_targets)
            deals = len(open_opps)
            closed_total = len(won_opps) + len(lost_opps)
            win_rate = (100.0 * len(won_opps) / closed_total) if closed_total > 0 else 0.0
            at_risk = sum(1 for o in open_opps if (o.get("heat") or "").lower() in ("cold", "comatose"))

        # ── Report row ──
        print(f"{role:<20}  {money(pipeline):<14}  {money(quota):<14}  {money(achieved):<14}  "
              f"{deals:<6}  {win_rate:<7.1f}%  {at_risk:<6}")

        # ── Flag suspicious zeros ──
        check(role, "Pipeline",  pipeline,  empty_label="no open opps in scope")
        check(role, "Quota",     quota,     empty_label="no targets attributable to this user")
        check(role, "Achieved",  achieved,  allow_zero=(role == "restricted_partner"),
              empty_label="no won opps in scope")
        check(role, "Deals",     deals,     empty_label="0 open deals")

    print()
    if PROBLEMS:
        print(f"── {len(PROBLEMS)} SUSPICIOUS ZEROS ──")
        for p in PROBLEMS:
            print(p)
        return 1
    print("── every KPI has non-zero data for every role ──")
    return 0


if __name__ == "__main__":
    sys.exit(main())
