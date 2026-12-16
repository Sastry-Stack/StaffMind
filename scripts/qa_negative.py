"""Devil's-advocate negative test pack — hostile inputs, auth bypass attempts,
cross-tenant probes, in-use guards. Designed to fail loud."""
import json
import sys
import urllib.request
import urllib.error

B = "http://localhost:8700/api/v1"


def login(email, password="dev"):
    body = json.dumps({"email": email, "password": password}).encode()
    req = urllib.request.Request(f"{B}/auth/local-login", data=body,
                                 headers={"Content-Type": "application/json"},
                                 method="POST")
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read()).get("access_token")
    except urllib.error.HTTPError as e:
        return e.code, None


def request(method, path, token=None, body=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(f"{B}{path}", data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def probe(label, want, got):
    mark = "PASS" if got == want else "FAIL"
    print(f"  [{mark}] {label:<55} got={got} want={want}")
    return got == want


def main():
    print("─── Login ───")
    admin_code, admin_tok = login("org.admin.dev@pinacca.com")
    rep_code, rep_tok = login("njeedigunta@pinacca.com")
    print(f"  admin login -> {admin_code}, rep login -> {rep_code}")

    pass_count = 0
    total = 0

    def t(label, want, got):
        nonlocal pass_count, total
        total += 1
        if probe(label, want, got):
            pass_count += 1

    print("\n─── Auth-layer hostile ───")
    code, _ = login("org.admin.dev@pinacca.com", "wrong-password-xyz")
    t("login with wrong password", 401, code)
    code, _ = login("nobody@example.com", "anything")
    t("login with unknown email", 401, code)
    code, _ = request("POST", "/auth/local-login", body={"email": "not-an-email", "password": "x"})
    t("login with malformed email", 422, code)
    code, _ = request("GET", "/leads")
    t("no token on protected endpoint", 401, code)
    code, _ = request("GET", "/leads", token="bogus.jwt.string")
    t("bogus token", 401, code)

    print("\n─── Role-gate hostile (rep tries privileged writes) ───")
    code, _ = request("POST", "/email-templates", token=rep_tok,
                      body={"name": "valid name", "category": "x", "subject": "x", "body": "x"})
    t("rep create email-template (valid body)", 403, code)
    code, _ = request("POST", "/knowledge", token=rep_tok,
                      body={"title": "valid title", "category": "x", "body": "x"})
    t("rep create knowledge (valid body)", 403, code)
    code, _ = request("POST", "/lead-sources", token=rep_tok,
                      body={"code": "hack", "label": "X"})
    t("rep create lead-source", 403, code)
    code, _ = request("POST", "/regions", token=rep_tok,
                      body={"code": "ZZ", "name": "X", "default_currency": "USD"})
    t("rep create region", 403, code)
    code, _ = request("DELETE", f"/leads/{json.loads(request('GET', '/leads?page_size=1', admin_tok)[1])['items'][0]['id']}",
                      token=rep_tok)
    t("rep delete an existing lead", 403, code)

    print("\n─── Input validation hostile ───")
    regions = json.loads(request("GET", "/regions", admin_tok)[1])
    region_id = regions[0]["id"]
    code, _ = request("POST", "/leads", token=admin_tok,
                      body={"subject": "ok subject", "source_channel": "ghost_channel", "region_id": region_id})
    t("lead create unknown source", 422, code)
    code, _ = request("POST", "/regions", token=admin_tok,
                      body={"code": "US", "name": "dup", "default_currency": "USD"})
    t("duplicate region code POST", 409, code)
    code, _ = request("POST", "/regions", token=admin_tok,
                      body={"code": "bad code spaces", "name": "x", "default_currency": "USD"})
    t("region create invalid code", 422, code)
    code, _ = request("POST", "/regions", token=admin_tok,
                      body={"code": "AA", "name": "x", "default_currency": "BAD"})
    t("region create invalid currency", 422, code)

    print("\n─── In-use guard (delete-with-references) ───")
    sources = json.loads(request("GET", "/lead-sources", admin_tok)[1])
    busy_source = next(s for s in sources if s["code"] == "inbound_marketing")
    code, _ = request("DELETE", f"/lead-sources/{busy_source['id']}", token=admin_tok)
    t("delete busy lead-source", 409, code)
    busy_region = next(r for r in regions if r["code"] == "US")
    code, _ = request("DELETE", f"/regions/{busy_region['id']}", token=admin_tok)
    t("delete busy region", 409, code)

    print("\n─── Cross-tenant / lookup hostile ───")
    fake = "00000000-0000-0000-0000-000000000000"
    code, _ = request("GET", f"/leads/{fake}", token=admin_tok)
    t("GET nonexistent lead", 404, code)
    code, _ = request("GET", f"/opportunities/{fake}", token=admin_tok)
    t("GET nonexistent opportunity", 404, code)
    code, _ = request("GET", f"/accounts/{fake}", token=admin_tok)
    t("GET nonexistent account", 404, code)
    code, _ = request("PATCH", f"/leads/{fake}/bant", token=admin_tok, body={"budget": True})
    t("PATCH BANT on nonexistent lead", 404, code)

    print(f"\n─── Negative pack: {pass_count}/{total} pass ───")
    sys.exit(0 if pass_count == total else 1)


if __name__ == "__main__":
    main()
