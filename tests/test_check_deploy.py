"""The deploy checker's diagnosis, without touching the network.

This tool exists to be trusted at the worst moment — someone is staring at a
blank page in production and needs to know which of five identical-looking
failures they have. So the mapping from "what the health endpoint said" to
"which setting is wrong" is pinned here, along with the two judgements that are
easy to get subtly wrong:

  * a critical dependency down is NOT READY; an optional one is DEGRADED, and
    conflating them either blocks a deploy that would have worked or waves
    through one that cannot serve a request;
  * production is inferred from BEHAVIOUR (is the schema closed?) rather than
    from anything the app claims about itself.

No network: `_get` is replaced. A diagnostic that needs a live deployment to
test is a diagnostic nobody tests.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "check_deploy.py"


def _load():
    spec = importlib.util.spec_from_file_location("check_deploy", _SCRIPT)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


cd = _load()


def _responses(**routes):
    """Stub `_get` from a {path_suffix: (status, body)} map."""
    def fake(url: str):
        for suffix, result in routes.items():
            if url.endswith(suffix):
                return result
        return (404, "")
    return fake


def _health(**services):
    return json.dumps({"status": "ok", "services": services})


ALL_OK = dict(postgres="ok", redis="ok", nats="ok", meilisearch="ok", minio="ok")


# -- the verdict ------------------------------------------------------------

def test_a_healthy_production_deployment_is_ready(monkeypatch, capsys):
    monkeypatch.setattr(cd, "_get", _responses(**{
        "/health/liveness": (200, "{}"),
        "/openapi.json": (404, ""),          # closed => production
        "/api/v1/health": (200, _health(**ALL_OK)),
    }))
    assert cd.check_api("https://api") == 0
    assert "VERDICT  ready" in capsys.readouterr().out


def test_a_critical_dependency_down_is_not_ready(monkeypatch, capsys):
    monkeypatch.setattr(cd, "_get", _responses(**{
        "/health/liveness": (200, "{}"),
        "/openapi.json": (404, ""),
        "/api/v1/health": (200, _health(**{**ALL_OK, "postgres": "fail"})),
    }))
    assert cd.check_api("https://api") == 1
    out = capsys.readouterr().out
    assert "not ready" in out and "postgres" in out
    # And it names the setting, not just the symptom.
    assert "database-url" in out


def test_an_optional_dependency_down_is_degraded_not_blocked(monkeypatch, capsys):
    """Meilisearch down means search falls back to the database. Failing a
    deploy for that would block a release that works."""
    monkeypatch.setattr(cd, "_get", _responses(**{
        "/health/liveness": (200, "{}"),
        "/openapi.json": (404, ""),
        "/api/v1/health": (200, _health(**{**ALL_OK, "meilisearch": "fail"})),
    }))
    assert cd.check_api("https://api") == 0
    assert "degraded" in capsys.readouterr().out


def test_an_unreachable_api_is_distinguished_from_an_unhealthy_one(
    monkeypatch, capsys
):
    """Exit 2, not 1. "The API is down" and "the API is up and cannot reach its
    database" need different people looking at different things."""
    monkeypatch.setattr(cd, "_get", _responses(**{
        "/health/liveness": (0, "timed out"),
    }))
    assert cd.check_api("https://api") == 2
    assert "UNREACHABLE" in capsys.readouterr().out


# -- production is inferred from behaviour ---------------------------------

def test_a_public_schema_means_the_app_is_not_running_as_production(
    monkeypatch, capsys
):
    """`main.py` serves the schema only when APP_ENV != production. If it
    answers, the fail-fast config guard never ran either — so this is reported
    as a failure even when every service is healthy."""
    monkeypatch.setattr(cd, "_get", _responses(**{
        "/health/liveness": (200, "{}"),
        "/openapi.json": (200, '{"openapi":"3.1.0"}'),   # PUBLIC
        "/api/v1/health": (200, _health(**ALL_OK)),
    }))
    assert cd.check_api("https://api") == 1
    out = capsys.readouterr().out
    assert "NOT production" in out
    assert "readable by anyone" in out
    assert "guard has not run" in out


# -- the "one fault, not five" call ---------------------------------------

def test_every_data_service_down_is_reported_as_a_single_fault(
    monkeypatch, capsys
):
    """The real failure mode: all five fail because the hostnames are still the
    docker-compose defaults. Reporting five problems sends someone chasing five
    fixes."""
    monkeypatch.setattr(cd, "_get", _responses(**{
        "/health/liveness": (200, "{}"),
        "/openapi.json": (404, ""),
        "/api/v1/health": (200, _health(
            postgres="fail", redis="fail", nats="fail",
            meilisearch="fail", minio="fail")),
    }))
    assert cd.check_api("https://api") == 1
    out = capsys.readouterr().out
    assert "ONE fault, not several" in out
    assert "docker-compose" in out


def test_one_critical_down_is_not_called_a_single_shared_fault(
    monkeypatch, capsys
):
    """The inverse guard: postgres alone down is its own problem, and the
    "they're all the same fault" paragraph would be a wrong lead."""
    monkeypatch.setattr(cd, "_get", _responses(**{
        "/health/liveness": (200, "{}"),
        "/openapi.json": (404, ""),
        "/api/v1/health": (200, _health(**{**ALL_OK, "postgres": "fail"})),
    }))
    cd.check_api("https://api")
    assert "ONE fault, not several" not in capsys.readouterr().out


# -- the frontend proxy ----------------------------------------------------

def test_a_page_that_loads_with_a_broken_api_proxy_is_reported(
    monkeypatch, capsys
):
    """The most confusing failure of the set — the SPA renders and then every
    action times out. Found live on 2026-08-21, after the database wiring had
    already been diagnosed."""
    monkeypatch.setattr(cd, "_get", _responses(**{
        "/health/liveness": (404, ""),      # proxy not forwarding
        "/": (200, "<title>StaffMind</title>"),
    }))
    assert cd.check_frontend("https://fe") == 1
    out = capsys.readouterr().out
    assert "SPA served" in out
    assert "api proxy     BROKEN" in out
    assert "API_UPSTREAM" in out


def test_a_working_frontend_passes(monkeypatch, capsys):
    monkeypatch.setattr(cd, "_get", _responses(**{
        "/health/liveness": (200, "{}"),
        "/": (200, "<title>StaffMind</title>"),
    }))
    assert cd.check_frontend("https://fe") == 0
    assert "api proxy     ok" in capsys.readouterr().out


# -- it must not become the thing that breaks --------------------------------

def test_output_is_pure_ascii():
    """A Windows console is cp1252 and raised UnicodeEncodeError mid-report on
    a single arrow character. A diagnostic that crashes while diagnosing is
    worse than no diagnostic, and pipeline logs are no kinder."""
    text = _SCRIPT.read_text(encoding="utf-8")
    offenders = sorted({c for c in text if ord(c) > 127})
    assert not offenders, f"non-ASCII in the checker: {offenders}"


def test_no_network_call_can_raise(monkeypatch):
    """`_get` swallows everything: DNS failure, TLS failure, timeout. "I cannot
    reach it" is one of the answers this tool exists to give, not a crash."""
    def explode(*_a, **_k):
        raise OSError("name or service not known")
    monkeypatch.setattr(cd.urllib.request, "urlopen", explode)
    status, body = cd._get("https://nope.invalid")
    assert status == 0 and "not known" in body


def test_every_service_the_health_endpoint_reports_has_a_diagnosis():
    """A service with no entry prints "(unknown service)" and no guidance —
    which is the tool failing at its one job.

    This used to read health.py as TEXT and split on the first `services = {`,
    which is the READINESS map — so it pinned the wrong endpoint entirely, and
    a reformat or a renamed local would have silently changed what it checked.
    It imports the declared list instead: one name, one meaning, and a real
    ImportError if it ever goes away.
    """
    from src.routers.health import HEALTH_SERVICES

    assert HEALTH_SERVICES, "health.py declares no services"
    missing = set(HEALTH_SERVICES) - set(cd.DIAGNOSIS)
    assert not missing, f"health.py reports {missing} with no diagnosis entry"


@pytest.mark.parametrize("name", ["postgres", "redis"])
def test_the_two_services_nothing_works_without_are_marked_critical(name):
    critical, _setting, _why = cd.DIAGNOSIS[name]
    assert critical is True


def test_the_ones_the_endpoint_calls_unused_are_not_marked_critical():
    """NATS is deployed and unlit (ADR-002); search is Postgres ILIKE;
    documents are Azure Blob. This table said so before the endpoint did — the
    tool knew and `/health` didn't, which is how `degraded` became permanent.
    Driven off the endpoint's own set so the two can no longer drift apart."""
    from src.routers.health import _NOT_IN_USE_SERVICES

    assert _NOT_IN_USE_SERVICES
    for name in _NOT_IN_USE_SERVICES:
        critical, _setting, _why = cd.DIAGNOSIS[name]
        assert critical is False, f"{name} is unused but marked critical"


def test_not_in_use_is_not_counted_as_down(monkeypatch, capsys):
    """The verifier reads `{"ok","up","healthy"}` as healthy, so the new
    `not_in_use` state would otherwise have been counted DOWN and every
    correctly-configured deploy would have reported itself degraded — the same
    false alarm, moved one layer out."""
    monkeypatch.setattr(cd, "_get", _responses(**{
        "/health/liveness": (200, "{}"),
        "/openapi.json": (404, ""),
        "/api/v1/health": (200, _health(
            postgres="ok", redis="ok", nats="not_in_use",
            meilisearch="not_in_use", minio="not_in_use")),
    }))
    assert cd.check_api("https://api") == 0
    out = capsys.readouterr().out
    assert "VERDICT  ready" in out
    assert "degraded" not in out
    # Reported, but with no verdict attached and no setting to go fix.
    assert "nats         n/a" in out
    assert "NATS_URL" not in out

# -- schema / migrations: the question a deploy actually asks ---------------

def _ready(schema, **extra):
    import json as _j
    return _j.dumps({"services": {"postgres": "ok", "redis": "ok",
                                  "schema": schema}, **extra})


def test_migrations_not_run_blocks_the_verdict(monkeypatch, capsys):
    """A schema `behind` serves a login page and then 500s on the first query
    touching a migrated table -- which reads as an application bug rather than
    a deploy step nobody ran. Every service can be `ok` and this still blocks."""
    monkeypatch.setattr(cd, "_get", _responses(**{
        "/health/liveness": (200, "{}"),
        "/openapi.json": (404, ""),
        "/api/v1/health": (200, _health(**ALL_OK)),
        "/health/readiness": (503, _ready(
            "behind",
            schema_revision={"current": ["0056_migration_runs"],
                             "heads": ["0066_contact_email_optional"]},
            detail="Database schema is behind this build -- run alembic upgrade head.")),
    }))
    assert cd.check_api("https://api") == 1
    out = capsys.readouterr().out
    assert "BEHIND" in out
    assert "migrations for this build have not run" in out
    # The two revisions, so the gap is visible rather than asserted.
    assert "0056_migration_runs" in out and "0066_contact_email_optional" in out


def test_a_schema_AHEAD_is_reported_but_does_not_block(monkeypatch, capsys):
    """Mirrors the readiness endpoint's own judgement: the app was rolled back
    and the database was not. Refusing traffic would turn a rollback into an
    outage."""
    monkeypatch.setattr(cd, "_get", _responses(**{
        "/health/liveness": (200, "{}"),
        "/openapi.json": (404, ""),
        "/api/v1/health": (200, _health(**ALL_OK)),
        "/health/readiness": (200, _ready("ahead")),
    }))
    assert cd.check_api("https://api") == 0
    out = capsys.readouterr().out
    assert "AHEAD" in out
    assert "rolled back" in out


def test_a_migrated_database_says_so(monkeypatch, capsys):
    monkeypatch.setattr(cd, "_get", _responses(**{
        "/health/liveness": (200, "{}"),
        "/openapi.json": (404, ""),
        "/api/v1/health": (200, _health(**ALL_OK)),
        "/health/readiness": (200, _ready("ok")),
    }))
    assert cd.check_api("https://api") == 0
    assert "migration head" in capsys.readouterr().out


def test_a_build_without_the_readiness_endpoint_is_not_accused(
    monkeypatch, capsys
):
    """An older build that has no readiness payload must not be reported as
    having failed migrations -- absence of evidence is not a fault."""
    monkeypatch.setattr(cd, "_get", _responses(**{
        "/health/liveness": (200, "{}"),
        "/openapi.json": (404, ""),
        "/api/v1/health": (200, _health(**ALL_OK)),
        "/health/readiness": (0, "connection refused"),
    }))
    assert cd.check_api("https://api") == 0
    out = capsys.readouterr().out
    assert "BEHIND" not in out
    # No schema VERDICT of any kind -- checked by the status words the schema
    # branch prints, not by the word "schema", which also appears in the
    # production line ("schema and docs are correctly closed").
    for verdict in ("migration head", "BEHIND", "AHEAD", "nothing stamped"):
        assert verdict not in out, f"reported {verdict!r} with no readiness data"
    assert "VERDICT  ready" in out


def test_schema_is_not_counted_as_a_data_service(monkeypatch, capsys):
    """`schema` is critical but it is not a host you can misconfigure, so it
    must not feed the "all data services are down = one wiring fault"
    heuristic -- that would stop the real hint from ever printing."""
    monkeypatch.setattr(cd, "_get", _responses(**{
        "/health/liveness": (200, "{}"),
        "/openapi.json": (404, ""),
        "/api/v1/health": (200, _health(
            postgres="fail", redis="fail", nats="fail",
            meilisearch="fail", minio="fail")),
        "/health/readiness": (503, _ready("behind")),
    }))
    cd.check_api("https://api")
    assert "ONE fault, not several" in capsys.readouterr().out

# -- WHICH kind of broken proxy (they need different fixes) ------------------

def test_azures_own_unavailable_page_is_named_as_such(monkeypatch, capsys):
    """The real val-staffmind-sandbox failure. Azure returns its "Container App -
    Unavailable" page with a 404 when API_UPSTREAM names a hostname no app is
    serving -- so the request never reaches the API and its logs show nothing.
    Reporting this as "left at the docker defaults" (the first diagnosis) sends
    someone to check a value that is in fact set."""
    monkeypatch.setattr(cd, "_get", _responses(**{
        "/health/liveness": (404, "<html><title>Azure Container App - "
                                  "Unavailable</title></html>"),
        "/": (200, "<title>StaffMind</title>"),
    }))
    assert cd.check_frontend("https://fe") == 1
    out = capsys.readouterr().out
    assert "Azure answered, not the API" in out
    assert "NO app is" in out
    assert "logs will show nothing" in out
    assert "INTERNAL FQDN" in out


def test_an_unresolvable_upstream_reads_as_nothing_answered(monkeypatch, capsys):
    """A 502/504 IS the docker-default case -- nginx cannot resolve `api`. This
    is the branch that diagnosis actually belongs to."""
    monkeypatch.setattr(cd, "_get", _responses(**{
        "/health/liveness": (502, "<html>502 Bad Gateway</html>"),
        "/": (200, "<title>StaffMind</title>"),
    }))
    assert cd.check_frontend("https://fe") == 1
    out = capsys.readouterr().out
    assert "Nothing answered upstream" in out
    assert "api:8700" in out
    assert "Azure answered" not in out


def test_a_real_api_404_suggests_a_doubled_prefix(monkeypatch, capsys):
    """The API answering 404 with its own body is a third thing: the route is
    wrong, not the host -- typically API_UPSTREAM carrying a path, so the API
    sees /api/api/v1/..."""
    monkeypatch.setattr(cd, "_get", _responses(**{
        "/health/liveness": (404, '{"error":{"code":"HTTP_404"}}'),
        "/": (200, "<title>StaffMind</title>"),
    }))
    assert cd.check_frontend("https://fe") == 1
    out = capsys.readouterr().out
    assert "doubled prefix" in out
    assert "Azure answered" not in out
