#!/usr/bin/env python3
"""Point this at a deployment and it names what is misconfigured, and why.

    python scripts/check_deploy.py https://<api-host>
    python scripts/check_deploy.py https://<api-host> https://<frontend-host>

WHY THIS EXISTS. A deploy of this app fails in a small number of ways, and every
one of them presents identically from the browser: a blank page, a spinner, or
"upstream connect error". The information needed to tell them apart is already
published by `/api/v1/health` -- but reading it means knowing that
`postgres: fail` means a connection string still holds a docker-compose
hostname, that a reachable `/api/v1/openapi.json` means the app is NOT running
as production, and that a 502 on a data-service URL means someone put HTTP
ingress in front of a database. This turns that knowledge into output.

Stdlib only, and read-only: it makes GET requests to endpoints that require no
authentication. Safe to run against production, and safe to run as a pipeline
gate -- the exit code is the verdict.

    0  ready to serve traffic
    1  a critical dependency is down, or the app is not running as production
    2  could not reach the API at all
"""

from __future__ import annotations

# ASCII only, deliberately. A Windows console defaults to cp1252 and a single
# arrow character raised UnicodeEncodeError mid-report -- a diagnostic tool that
# crashes while diagnosing is worse than no tool. Pipeline logs are no kinder.

import json
import sys
import urllib.error
import urllib.request

TIMEOUT = 20

#: Why a service reports `fail`, and the setting that governs it. Keyed by the
#: name the health endpoint uses. The ACA note is on every one of them because
#: app-to-app traffic there is nothing like docker-compose: a compose hostname
#: (`postgres:5432`) does not resolve, and TCP services additionally need
#: INTERNAL TCP ingress on the target app -- HTTP ingress cannot carry Postgres
#: or Redis, which is what produces "upstream connect error" on their URLs.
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
    # Note: nats / meilisearch / minio normally arrive as `not_in_use` now --
    # the endpoint finally agrees with what this table has always said -- and
    # are printed without a verdict. These entries stay for the day one of them
    # is lit and starts reporting ok/fail again.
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
    """(status, body). Never raises -- an unreachable host is a result, not a
    crash, because 'the API is down' is one of the answers this reports."""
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

    # Production is inferred from BEHAVIOUR, not from a claim: `main.py` serves
    # the schema and Swagger UI only when APP_ENV != production. If they answer,
    # the fail-fast config guard never ran either -- so passwordless login, dev
    # default secrets and a mock LLM are all unchecked.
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
        # `not_in_use` is the endpoint saying the dependency is deployed and no
        # code path calls it. Counting it DOWN would fail every deploy of a
        # correctly-configured build; counting it `ok` would claim a
        # reachability nobody established. It gets no verdict and no diagnosis,
        # because there is no problem here to fix.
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
    """Migration state. Returns (rc, reported) -- `reported` is False when the
    endpoint is absent, so an older build is not accused of being broken.

    Separate from /health because `schema` is only in the READINESS payload,
    and it answers the question a deploy actually asks: did the migrations run?
    A schema `behind` serves a login page and then 500s on the first query,
    which reads as an application bug rather than a missing deploy step.
    """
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
        # Deliberately not fatal, mirroring the readiness endpoint: refusing
        # traffic here would turn a rollback into an outage.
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
    """The SPA, and whether its nginx can actually reach the API.

    Worth its own check because a frontend that loads while its `/api` proxy is
    misconfigured is the most confusing failure of the set: the page renders,
    and then every action times out. `API_UPSTREAM` / `API_SCHEME` left at the
    docker defaults is the documented cause.
    """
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

    # WHICH kind of broken, because they need different fixes and the status
    # code alone does not separate them. Learned the hard way on
    # val-staffmind-sandbox: the first diagnosis was "left at the docker defaults",
    # which the evidence then ruled out -- an unresolvable name gives 502, not
    # 404, so the value was set, just set to a hostname nothing serves.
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
