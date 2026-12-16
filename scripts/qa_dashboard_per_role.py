"""Per-role dashboard audit.

Log in as each of the 10 seeded roles, hit the dashboard-flavor endpoints
they'd actually see on / (Dashboard.tsx), and dump the numbers so a
human can eyeball whether the KPIs make sense for that role.

For roles that CAN'T call /reports/sales-leader-dashboard (sales_rep,
pre_sales, restricted_partner — see reportPermissions.ts) we call
/opportunities and synthesize what the Dashboard's client-side path
would show them.
"""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request

B = "http://localhost:8700/api/v1"

ROLES = [
    ("super_admin",         "super.admin.dev@pinacca.com"),
    ("org_admin",           "org.admin.dev@pinacca.com"),
    ("exec",                "exec.dev@pinacca.com"),
    ("sales_manager",       "sales.manager.dev@pinacca.com"),
    ("sales_ops",           "sales.ops.dev@pinacca.com"),
    ("marketing_lead",      "marketing.lead.dev@pinacca.com"),
    ("pre_sales",           "pre.sales.dev@pinacca.com"),
    ("sales_rep",           "sales.rep.dev@pinacca.com"),
    ("delivery_pmo_user",   "delivery.pmo.user.dev@pinacca.com"),
    ("restricted_partner",  "restricted.partner.dev@pinacca.com"),
]

REPORT_VIEWERS = {"sales_manager", "sales_ops", "marketing_lead", "exec",
                  "org_admin", "super_admin", "delivery_pmo_user"}


def login(email: str) -> str | None:
    body = json.dumps({"email": email, "password": "dev"}).encode()
    req = urllib.request.Request(
        f"{B}/auth/local-login", data=body,
        headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.loads(resp.read()).get("access_token")
    except urllib.error.HTTPError as e:
        return None


def call(path: str, token: str) -> tuple[int, dict | list | None]:
    req = urllib.request.Request(f"{B}{path}", headers={"Authorization": f"Bearer {token}"}, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as e:
        try: body = json.loads(e.read())
        except Exception: body = None
        return e.code, body


def money(v) -> str:
    try: return f"${float(v):>10,.0f}"
    except Exception: return str(v)


def report_row(role: str, dashboard_bucket: str, target: str, achieved: str,
               open_opps: str, pipeline: str, wins_ytd: str, notes: str) -> None:
    print(f"  {role:<18} bucket={dashboard_bucket:<8} target={target} achieved={achieved} open={open_opps} pipe={pipeline} wins={wins_ytd}")
    if notes:
        print(f"    ↳ {notes}")


def audit_role(role: str, email: str) -> None:
    tok = login(email)
    if not tok:
        print(f"\n{role}: LOGIN FAILED for {email}")
        return

    # Bucket = which dashboardView the Dashboard.tsx will render for them.
    # Mirror of personaForRole in Dashboard.tsx.
    bucket = {
        "sales_rep":          "ae",
        "sales_manager":      "manager",
        "sales_ops":          "revops",
        "marketing_lead":     "manager",
        "pre_sales":          "ae",
        "delivery_pmo_user":  "manager",
        "restricted_partner": "ae",
        "exec":               "ceo",
        "org_admin":          "revops",
        "super_admin":        "revops",
    }.get(role, "ae")

    if role in REPORT_VIEWERS:
        code, payload = call("/reports/sales-leader-dashboard?fiscal_year=2026&quarter=3", tok)
        if code == 200 and isinstance(payload, dict):
            report_row(
                role, bucket,
                money(payload.get("target_total")),
                money(payload.get("achieved_total")),
                str(payload.get("total_open_opportunities", 0)),
                money(payload.get("pipeline_total")),
                str(payload.get("closed_won_count", 0)),
                "",
            )
        else:
            print(f"\n{role}: sales-leader-dashboard returned {code}")
    else:
        # Client-side synthesis fallback — call /opportunities + summarize.
        code, payload = call("/opportunities?page_size=200", tok)
        items = (payload or {}).get("items", []) if isinstance(payload, dict) else []
        n_open  = sum(1 for o in items if o.get("close_outcome") in (None, ""))
        n_won   = sum(1 for o in items if o.get("close_outcome") in ("won", "won_provisional"))
        pipe    = sum(float(o.get("tcv_amount") or 0) for o in items if o.get("close_outcome") in (None, ""))
        wins    = sum(float(o.get("tcv_amount") or 0) for o in items if o.get("close_outcome") in ("won", "won_provisional"))
        notes = f"scoped list — no server-side dashboard for this role"
        report_row(role, bucket, "—", money(wins), str(n_open), money(pipe), str(n_won), notes)


def main() -> int:
    print("=== Dashboard per role — what each user sees on / today ===\n")
    for role, email in ROLES:
        audit_role(role, email)
    return 0


if __name__ == "__main__":
    sys.exit(main())
