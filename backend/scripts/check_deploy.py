#!/usr/bin/env python3

from __future__ import annotations


import json
import sys
import urllib.error
import urllib.request

TIMEOUT = 20

DIAGNOSIS: dict[str, tuple[bool, str, str]] = {
    "postgres": (
        True, "database-url / database-url-sync",
        "Needs INTERNAL TCP ingress on the postgres app, and a URL that dials "
        "<app-name>:5432. Nothing else in the product works without this.",
    ),
    "redis": (
        True, "redis-url",
        "Needs INTERNAL TCP ingress on the redis app, dialled as "
        "<app-name>:6379. Sessions, rate limits and every Celery job need it.",
    ),
    "schema": (
        True, "the migrate job (`alembic upgrade head`)",
        "The database schema is BEHIND this build: the ORM references columns "
        "the database does not have, so every query touching a migrated table "
        "500s. Run the migrate job before routing traffic.",
    ),
    "nats": (
        False, "NATS_URL / NATS_MONITORING_URL",
        "Currently unused by the product (ADR-002 -- the bus is deployed and "
        "not lit), so a failure here changes no behaviour today.",
    ),
    "meilisearch": (
        False, "MEILI_HOST",
        "Global search degrades to database queries. Not fatal.",
    ),
    "minio": (
        False, "S3_ENDPOINT / S3_ACCESS_KEY / S3_SECRET_KEY",
        "Document upload and download fail. For production, prefer Azure Blob "
        "(DOCUMENT_STORAGE_PROVIDER=azure) over the bundled MinIO.",
    ),
}


def _get(url: str) -> tuple[int, str]:
    req = urllib.request.Request(url, headers={"User-Agent": "check_deploy"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace")
    except Exception as exc:  # noqa: BLE001 -- DNS, TLS, timeout all land here
        return 0, str(exc)


def _line(label: str, value: str) -> None:
    print(f"  {label:<14}{value}")


def check_api(base: str) -> int:
    base = base.rstrip("/")
    print(f"API  {base}")

    status, body = _get(f"{base}/api/v1/health/liveness")
    if status != 200:
        _line("liveness", f"UNREACHABLE ({status or 'no response'}) -- {body[:160]}")
        print()
        print("The API is not answering. Check the container app has a running "
              "revision and that its ingress target port is 8700.")
        return 2
    _line("liveness", "ok -- the process is up")

    schema_status, _ = _get(f"{base}/api/v1/openapi.json")
    is_prod = schema_status == 404
    if is_prod:
        _line("environment", "production -- schema and docs are correctly closed")
    else:
        _line("environment", "NOT production -- /api/v1/openapi.json is PUBLIC")
        print("                  Every route and schema is readable by anyone, "
              "and the")
        print("                  fail-fast config guard has not run: "
              "passwordless login,")
        print("                  dev-default secrets and a mock LLM would all "
              "boot silently.")

    status, body = _get(f"{base}/api/v1/health")
    try:
        health = json.loads(body)
    except json.JSONDecodeError:
        _line("health", f"unparseable response ({status}): {body[:160]}")
        return 1

    services = health.get("services", {})
    email = health.get("email") or {}
    critical_down: list[str] = []
    optional_down: list[str] = []

    print("  services")
    for name, state in services.items():
        critical, setting, why = DIAGNOSIS.get(
            name, (False, "(unknown service)", "")
        )
        reported = str(state).lower()
        if reported == "not_in_use":
            print(f"    {name:<13}n/a  -- not used by this build")
            continue
        ok = reported in {"ok", "up", "healthy"}
        mark = "ok  " if ok else ("FAIL" if critical else "down")
        print(f"    {name:<13}{mark}")
        if not ok:
            (critical_down if critical else optional_down).append(name)
            print(f"                 -> {setting}")
            for chunk in _wrap(why, 60):
                print(f"                   {chunk}")

    if email:
        _line("email", f"{email.get('provider')} "
                       f"configured={email.get('configured')} "
                       f"status={email.get('status')}")

    schema_rc, schema_reported = check_readiness(base)

    print()
    if len(critical_down) == len(
        [n for n, (c, _s, _w) in DIAGNOSIS.items()
         if c and n in services and n != "schema"]
    ) and critical_down:
        print("ALL data services are unreachable -- that is ONE fault, not "
              "several.")
        print("The API's service hostnames are almost certainly still the "
              "docker-compose")
        print("defaults, which do not resolve in Azure Container Apps. Fix the "
              "connection")
        print("strings on api + worker + beat + the migrate job together.")
        print()

    if critical_down:
        print(f"VERDICT  not ready -- critical: {', '.join(critical_down)}")
        return 1
    if schema_rc:
        print("VERDICT  not ready -- the migrations for this build have not run")
        return 1
    if not is_prod:
        print("VERDICT  serving, but NOT as production (see environment above)")
        return 1
    if optional_down:
        print(f"VERDICT  ready, degraded -- optional: {', '.join(optional_down)}")
        return 0
    print("VERDICT  ready")
    return 0


def check_readiness(base: str) -> tuple[int, bool]:
    status, body = _get(f"{base}/api/v1/health/readiness")
    if status == 0:
        return 0, False
    try:
        payload = json.loads(body)
    except json.JSONDecodeError:
        return 0, False

    schema = str(payload.get("services", {}).get("schema", "")).lower()
    rev = payload.get("schema_revision") or {}
    if not schema:
        return 0, False

    if schema == "ok":
        _line("schema", "ok -- database is at this build's migration head")
        return 0, True
    if schema == "behind":
        _line("schema", "BEHIND -- migrations have NOT run for this build")
        for chunk in _wrap(str(payload.get("detail") or DIAGNOSIS["schema"][2]), 60):
            print(f"                {chunk}")
        if rev:
            _line("", f"db={rev.get('current')} build head={rev.get('heads')}")
        return 1, True
    if schema == "ahead":
        _line("schema", "AHEAD -- the database carries revisions this build "
                        "does not know")
        print("                The app was rolled back and the database was "
              "not. Not")
        print("                blocking, but the two need reconciling before "
              "the next")
        print("                migration runs.")
        return 0, True
    _line("schema", f"{schema} -- nothing stamped to compare against")
    return 0, True


def check_frontend(base: str) -> int:
    base = base.rstrip("/")
    print(f"\nFRONTEND  {base}")

    status, body = _get(f"{base}/")
    if status != 200:
        _line("page", f"HTTP {status or 'no response'} -- {body[:160]}")
        return 1
    _line("page", "ok -- SPA served"
          + (" (title found)" if "<title" in body.lower() else ""))

    status, body = _get(f"{base}/api/v1/health/liveness")
    if status == 200:
        _line("api proxy", "ok -- nginx reaches the API")
        return 0
    _line("api proxy", f"BROKEN -- HTTP {status or 'no response'}")
    print("                 -> API_UPSTREAM + API_SCHEME on the frontend app")

    if "Azure Container App - Unavailable" in body or "ContainerApp" in body:
        print("                   Azure answered, not the API: this is Azure's")
        print("                   own 'Container App - Unavailable' page, which")
        print("                   means API_UPSTREAM names a hostname NO app is")
        print("                   serving. The request never reached the API, so")
        print("                   its logs will show nothing. Commonly the")
        print("                   INTERNAL FQDN while the api app has external")
        print("                   ingress only. Compare:")
        print("                     az containerapp show -n <frontend> -g <rg> \\")
        print("                       --query \"properties.template.containers[0]"
              ".env[?name=='API_UPSTREAM']\"")
        print("                     az containerapp show -n <api> -g <rg> \\")
        print("                       --query properties.configuration.ingress.fqdn")
    elif status in (502, 503, 504):
        print("                   Nothing answered upstream -- an unresolvable")
        print("                   name (the docker default `api:8700` does not")
        print("                   resolve in ACA) or the api app has no running")
        print("                   revision.")
    elif status == 404:
        print("                   The API answered and has no such route --")
        print("                   check for a doubled prefix (API_UPSTREAM")
        print("                   carrying a path, giving /api/api/v1/...).")
    print("                   `scripts/aca_configure.sh` sets this from the api")
    print("                   app's live ingress FQDN, so it is right either way.")
    return 1


def _wrap(text: str, width: int) -> list[str]:
    out, line = [], ""
    for word in text.split():
        if len(line) + len(word) + 1 > width:
            out.append(line)
            line = word
        else:
            line = f"{line} {word}".strip()
    if line:
        out.append(line)
    return out


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    rc = check_api(argv[0])
    if len(argv) > 1:
        rc = check_frontend(argv[1]) or rc
    return rc


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
