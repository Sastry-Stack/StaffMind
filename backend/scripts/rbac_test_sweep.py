from __future__ import annotations

import json
import sys
import urllib.request
import urllib.error

API = "http://localhost:8700/api/v1"
PASSWORD = "Pinacca@1"

TEST_FLEET = [
    ("sales_rep",           "hema@pinacca.com"),
    ("pre_sales",           "mohan@pinacca.com"),
    ("marketing_lead",      "shishir@pinacca.com"),
    ("sales_ops",           "bala@pinacca.com"),
    ("sales_manager",       "kannan@pinacca.com"),
    ("exec",                "satya@pinacca.com"),
    ("restricted_partner",  "rolecheck.restricted_partner@pinacca.com"),
    ("org_admin",           "admin@pinacca.com"),
    ("delivery_pmo_system", "aditya@pinacca.com"),
]

ENDPOINTS: list[tuple[str, str, str, dict | None]] = [
    ("auth /me",                   "GET",  "/auth/me",                       None),
    ("users list",                 "GET",  "/users",                         None),
    ("users pending",              "GET",  "/users/pending",                 None),
    ("users create",               "POST", "/users",                         {
        "email": "rbacprobe.target@pinacca.com",
        "first_name": "RBAC", "last_name": "Probe",
        "role": "sales_rep",
        "region_id": "8b4c2b88-b6a2-4926-90b7-7d7114c0ad2a",
    }),
    ("leads list",                 "GET",  "/leads",                         None),
    ("opportunities list",         "GET",  "/opportunities",                 None),
    ("accounts list",              "GET",  "/accounts",                      None),
    ("activities list",            "GET",  "/activities",                    None),
    ("reports leaderboard",        "GET",  "/reports/leaderboard",           None),
    ("reports sales-leader dash",  "GET",  "/reports/sales-leader-dashboard", None),
    ("reports bob cockpit",        "GET",  "/reports/bob-cockpit",           None),
    ("agents budget",              "GET",  "/agents/budget",                 None),
    ("agents cockpit settings",    "GET",  "/agents/cockpit/settings",       None),
    ("agents decisions pending",   "GET",  "/agents/decisions/pending",      None),
    ("admin bob upload (probe)",   "POST", "/admin/bob/upload-csv",          {"csv": ""}),
    ("migration reconciliation",   "GET",  "/migration/reconciliation",      None),
    ("targets list",               "GET",  "/targets",                       None),
    ("forecast quarterly",         "GET",  "/forecast/quarterly-report",     None),
    ("sales-pairings list",        "GET",  "/sales-pairings",                None),
    ("service-offerings list",     "GET",  "/service-offerings",             None),
    ("org-settings schema",        "GET",  "/org/settings/schema",           None),
]


def http(method: str, path: str, token: str | None = None, body: dict | None = None) -> int:
    url = f"{API}{path}"
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status
    except urllib.error.HTTPError as e:
        return e.code
    except Exception:
        return -1


def login(email: str) -> str | None:
    url = f"{API}/auth/local-login"
    body = json.dumps({"email": email, "password": PASSWORD}).encode("utf-8")
    req = urllib.request.Request(
        url, data=body,
        headers={"Content-Type": "application/json"}, method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.loads(resp.read()).get("access_token")
    except Exception as e:
        print(f"  ! Login failed for {email}: {e}", file=sys.stderr)
        return None


def code_emoji(code: int) -> str:
    if code == 200 or code == 201:
        return f"✅{code}"
    if code == 204:
        return f"✅204"
    if code == 401:
        return f"🔒{code}"
    if code == 403:
        return f"⛔{code}"
    if code == 422:
        return f"⚠️{code}"
    if code == 404:
        return f"❓{code}"
    if code == 409:
        return f"⚠️{code}"
    if code >= 500:
        return f"💥{code}"
    return str(code)


def main() -> None:
    if http("GET", "/health") != 200:
        print("API not reachable at http://localhost:8700 — aborting.", file=sys.stderr)
        sys.exit(1)

    print(f"# RBAC Test Sweep — {len(TEST_FLEET)} roles × {len(ENDPOINTS)} endpoints")
    print()
    print("Legend: ✅ allowed (2xx) · 🔒 401 unauth · ⛔ 403 forbidden · ❓ 404 · ⚠️ 422 validation · 💥 5xx")
    print()

    tokens: dict[str, str | None] = {}
    print("## Login")
    print()
    print("| Role | User | Token? |")
    print("|---|---|---|")
    for role, email in TEST_FLEET:
        tok = login(email)
        tokens[role] = tok
        print(f"| `{role}` | `{email}` | {'✅' if tok else '🔒 FAILED'} |")
    print()
    print("`super_admin`: ❌ no live super_admin user exists in dev — correct per spec (vendor-only).")
    print()

    print("## Endpoint × Role matrix")
    print()
    header = "| Endpoint | " + " | ".join(role for role, _ in TEST_FLEET) + " |"
    sep = "|---|" + "---|" * len(TEST_FLEET)
    print(header)
    print(sep)
    for label, method, path, body in ENDPOINTS:
        row = [f"`{method} {path}`"]
        for role, _email in TEST_FLEET:
            tok = tokens.get(role)
            if not tok:
                row.append("—")
                continue
            code = http(method, path, token=tok, body=body)
            row.append(code_emoji(code))
        print("| " + " | ".join(row) + " |")
    print()


if __name__ == "__main__":
    main()
