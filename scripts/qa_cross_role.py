"""Cross-role API smoke.

For every role we care about, log in and exercise the main user-facing
endpoints. We don't assert a specific status code in most cases — we
assert *expected category* (200/2xx, 401, 403, 404) and flag any 5xx as
a hard failure. The output is a matrix that a human can scan to spot
"role X is unexpectedly 500/blocked on endpoint Y".

Usage:  PYTHONIOENCODING=utf-8 python scripts/qa_cross_role.py
"""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request

B = "http://localhost:8700/api/v1"

# Roles to probe and a representative .dev user for each. dev users were
# seeded explicitly for QA so their tokens are stable.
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

# Endpoints to probe — list-reads only (cheap, side-effect-free). The
# matrix tells us which roles can land on which surface; 5xx anywhere
# is a hard failure regardless of role.
ENDPOINTS = [
    ("/auth/me",                               "self profile"),
    ("/leads?page_size=5",                     "leads list"),
    ("/opportunities?page_size=5",             "opps list"),
    ("/accounts?page_size=5",                  "accounts list"),
    ("/contacts?page_size=5",                  "contacts list"),
    ("/activities?page_size=5",                "activities list"),
    ("/approval-requests?page_size=5",         "business approvals list"),
    ("/approval-requests/pending-for-me",      "approvals waiting on me"),
    ("/digests/subscriptions",                 "my digest subs"),
    ("/digests/subscriptions/org",             "org-wide digest subs"),
    ("/users?page_size=5",                     "users list"),
    ("/regions",                               "regions list"),
    ("/lead-sources",                          "lead sources"),
    ("/service-offerings",                     "service offerings"),
    ("/goals",                                 "goals list"),
    ("/reports/sales-leader-dashboard",        "sales-leader dashboard"),
    ("/search?q=acme&limit=5",                 "global search"),
    ("/org/email-integration",                 "email integration state"),
]


def login(email: str, password: str = "dev") -> str | None:
    try:
        body = json.dumps({"email": email, "password": password}).encode()
        req = urllib.request.Request(
            f"{B}/auth/local-login", data=body,
            headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.loads(resp.read()).get("access_token")
    except urllib.error.HTTPError as e:
        print(f"  login failed for {email}: {e.code}", file=sys.stderr)
        return None


def call(method: str, path: str, token: str) -> tuple[int, str]:
    headers = {"Authorization": f"Bearer {token}"}
    req = urllib.request.Request(f"{B}{path}", headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status, ""
    except urllib.error.HTTPError as e:
        try:
            detail = json.loads(e.read() or b"{}").get("detail", "")
            if isinstance(detail, dict):
                detail = detail.get("message", str(detail))
            return e.code, str(detail)[:60]
        except Exception:
            return e.code, ""


def categorize(code: int) -> str:
    if 200 <= code < 300:
        return "OK"
    if code == 401:
        return "401"
    if code == 403:
        return "403"  # role-gated — usually fine
    if code == 404:
        return "404"
    if 500 <= code < 600:
        return "5XX"  # hard failure
    return str(code)


def main() -> int:
    # Probe + grade.
    rows: list[tuple[str, dict[str, tuple[int, str]]]] = []
    tokens: dict[str, str | None] = {}
    for role, email in ROLES:
        tokens[role] = login(email)
        if not tokens[role]:
            rows.append((role, {}))
            continue
        result = {}
        for path, _label in ENDPOINTS:
            result[path] = call("GET", path, tokens[role])
        rows.append((role, result))

    # Print matrix.
    print(f"\n{'Endpoint':<42}", end="")
    for role, _ in ROLES:
        print(f"  {role[:14]:<14}", end="")
    print()
    print("-" * (42 + 16 * len(ROLES)))
    hard_fails: list[tuple[str, str, int, str]] = []
    for path, label in ENDPOINTS:
        print(f"{label:<42}", end="")
        for role, _ in ROLES:
            data = dict(rows)[role].get(path)
            if data is None:
                print(f"  {'NO_TOK':<14}", end="")
                continue
            code, detail = data
            cat = categorize(code)
            if cat == "5XX":
                hard_fails.append((role, label, code, detail))
            print(f"  {cat:<14}", end="")
        print()

    print()
    if hard_fails:
        print(f"--- {len(hard_fails)} 5XX FAILURES ---")
        for role, label, code, detail in hard_fails:
            print(f"  {role:<22} {label:<35} {code}  {detail}")
        return 1
    print("--- no 5XX failures ---")
    return 0


if __name__ == "__main__":
    sys.exit(main())
