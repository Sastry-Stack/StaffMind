"""Devil's-advocate end-to-end lifecycle smoke.

Creates a lead, runs it through MQL approve, SQL approve (with reasons that
must land on the Activity Timeline), promotes to an opportunity, advances
the opp through every stage, closes won, and verifies each step landed in
the DB + on the activity timeline. Cleans up at the end.
"""

import json
import sys
import time
import urllib.error
import urllib.request

B = "http://localhost:8700/api/v1"


def request(method, path, token=None, body=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(f"{B}{path}", data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status, json.loads(resp.read()) if resp.read.__self__.length else None
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def req(method, path, token=None, body=None):
    """Cleaner wrapper that returns parsed JSON or raises."""
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(f"{B}{path}", data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(r, timeout=15) as resp:
            raw = resp.read()
            return resp.status, json.loads(raw) if raw else None
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def login(email, password="dev"):
    code, body = req("POST", "/auth/local-login", body={"email": email, "password": password})
    if code != 200:
        raise SystemExit(f"login failed for {email}: {code}")
    return body["access_token"]


def check(label, ok, detail=""):
    mark = "PASS" if ok else "FAIL"
    print(f"  [{mark}] {label}{(' :: ' + detail) if detail else ''}")
    return ok


def _refuse_in_production():
    """This script creates + destroys demo-visible records (lead → opp
    → close-won → cleanup). NEVER run it against production."""
    import os
    if os.environ.get("APP_ENV", "development").lower() == "production":
        raise SystemExit(
            "REFUSING to run qa_lifecycle in production. This script "
            "seeds + destroys real records for verification. Set "
            "APP_ENV=development explicitly to bypass (dev only)."
        )


def main():
    _refuse_in_production()
    admin = login("org.admin.dev@pinacca.com")

    passed = total = 0

    def t(label, ok, detail=""):
        nonlocal passed, total
        total += 1
        if check(label, ok, detail):
            passed += 1

    print("─── Setup: pick a region ───")
    _, regions = req("GET", "/regions", admin)
    region_id = next(r["id"] for r in regions if r["code"] == "US")
    print(f"  region US = {region_id[:8]}...")

    print("\n─── 1. Create lead ───")
    code, lead = req("POST", "/leads", admin, {
        "subject": "QA E2E smoke — please ignore",
        "source_channel": "inbound_marketing",
        "region_id": region_id,
        "estimated_value": "150000",
        "currency": "USD",
    })
    t("lead created", code == 201, f"status={code}")
    lead_id = lead.get("id")
    if not lead_id:
        print("  no lead id; bailing")
        sys.exit(1)
    print(f"  lead_id={lead_id[:8]}...")
    t("lead status starts new", lead.get("status") == "new")
    t("MQL status starts pending", lead.get("mql_status") == "pending")

    print("\n─── 2. BANT toggles persist ───")
    code, lead = req("PATCH", f"/leads/{lead_id}/bant", admin,
                     {"budget": True, "authority": True, "need": True})
    t("PATCH bant ok", code == 200, f"status={code}")
    t("bant_state persisted", lead.get("bant_state", {}).get("budget") is True)

    print("\n─── 3. MQL approve with rationale ───")
    code, lead = req("POST", f"/leads/{lead_id}/mql/approve", admin,
                     {"score": 82, "rationale": "QA: strong fit"})
    t("MQL approve ok", code == 200, f"status={code}")
    t("mql_status=approved", lead.get("mql_status") == "approved")

    print("\n─── 4. SQL approve with rationale ───")
    code, lead = req("POST", f"/leads/{lead_id}/sql/approve", admin,
                     {"reason": "QA: budget + champion confirmed"})
    t("SQL approve ok", code == 200, f"status={code}")
    t("sql_status=approved", lead.get("sql_status") == "approved")
    t("lifecycle moved to qualified", lead.get("status") == "qualified")

    print("\n─── 5. Activity timeline shows the gate decisions ───")
    code, acts = req("GET", f"/activities?lead_id={lead_id}&limit=10", admin)
    t("activities listable", code == 200)
    items = acts.get("items", []) if isinstance(acts, dict) else []
    subjects = [a.get("subject") for a in items]
    t("MQL approved on timeline", "MQL approved" in subjects, f"subjects={subjects}")
    t("SQL approved on timeline", "SQL approved" in subjects)
    mql_act = next((a for a in items if a.get("subject") == "MQL approved"), None)
    t("MQL approve body has rationale", mql_act and "QA: strong fit" in (mql_act.get("body") or ""))

    print("\n─── 6. Promote to opportunity ───")
    # need a service offering
    code, sos = req("GET", "/service-offerings", admin)
    so_id = sos[0]["id"]
    code, opp = req("POST", f"/leads/{lead_id}/convert", admin, {
        "name": "QA E2E opp",
        "service_offering_id": so_id,
        "tcv_amount": "150000",
        "tcv_currency": "USD",
        "expected_close_date": "2026-12-31",
        "auto_account_name": "QA E2E Account",
    })
    t("convert ok", code == 201, f"status={code}, body={str(opp)[:200]}")
    opp_id = opp.get("id") if isinstance(opp, dict) else None
    if not opp_id:
        print("  no opp id; bailing")
        sys.exit(1)
    print(f"  opp_id={opp_id[:8]}...")
    t("opp starts qualifying", opp.get("stage") == "qualifying")

    print("\n─── 7. Advance opp through stages ───")
    for stage in ("developing", "proposing", "closing"):
        code, opp = req("POST", f"/opportunities/{opp_id}/stage", admin, {"new_stage": stage})
        t(f"advance to {stage}", code == 200 and opp.get("stage") == stage)

    print("\n─── 8. Close won (provisional) ───")
    code, opp = req("POST", f"/opportunities/{opp_id}/close-won", admin, {"provisional": True})
    t("close-won ok", code == 200, f"status={code}")
    t("close_outcome=won_provisional", opp.get("close_outcome") in ("won", "won_provisional"))

    print("\n─── 9. Verify opp shows in active opps for the account ───")
    acct_id = opp.get("account_id")
    if acct_id:
        code, opps_for_acct = req("GET", f"/opportunities?account_id={acct_id}&page_size=20", admin)
        items = opps_for_acct.get("items", []) if isinstance(opps_for_acct, dict) else []
        ids = {o.get("id") for o in items}
        t("opp listed under account", opp_id in ids)

    print("\n─── Cleanup ───")
    # WARNING: this script deliberately creates + destroys demo-visible
    # records. On every run it goes lead → opp → close-won → cleanup. If
    # you're prepping a demo, DO NOT RUN this script — the residue names
    # ("QA E2E smoke — please ignore") are self-evident but they surface
    # on the pipeline board / activity timeline until purged.
    #
    # The API DELETE for a converted lead returns 404 by business rule
    # (converted leads are locked). We chain: delete opp → reopen lead
    # → delete lead, so nothing leaks.
    code, _ = req("DELETE", f"/opportunities/{opp_id}", admin)
    print(f"  delete opp: {code}")

    # Reset the lead's status so it becomes deletable, then delete.
    # (PATCH endpoint accepts a subset of fields including status.)
    code, _ = req("PATCH", f"/leads/{lead_id}", admin, {"status": "disqualified"})
    if code == 200:
        code, _ = req("DELETE", f"/leads/{lead_id}", admin)
        print(f"  delete lead: {code}")
    else:
        print(f"  could not reset lead status: {code} — lead may leak")

    print(f"\n─── Lifecycle pack: {passed}/{total} pass ───")
    print("Reminder: this script is dev-only. Run 'scripts/rebalance_demo_data.py'")
    print("if any 'QA E2E' residue slips through — that scrubs the whole tenant.")
    sys.exit(0 if passed == total else 1)


if __name__ == "__main__":
    main()
