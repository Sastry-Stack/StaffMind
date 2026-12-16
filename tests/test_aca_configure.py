"""The ACA configurator's contract, without an Azure subscription.

This script mutates cloud infrastructure, so the properties worth pinning are
the ones that make it safe to hand to someone at 6pm on a Friday:

  * it does nothing unless APPLY=1 -- a reviewer can read the plan without
    holding credentials;
  * no secret is ever echoed, and values go in as `secretref:` rather than
    inline, because an inlined env var is stored in the revision spec in
    plaintext;
  * it covers EVERY service the compose file wires. That is the lint that
    matters: `docker-compose.aca.yml` is where a new dependency gets added, and
    a dependency this script does not know about is one more thing that works
    locally and cannot resolve in ACA -- which is the entire bug it exists for.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "aca_configure.sh"
COMPOSE = ROOT / "docker-compose.aca.yml"

TEXT = SCRIPT.read_text(encoding="utf-8")


def test_it_exists_and_is_a_bash_script():
    assert SCRIPT.exists()
    assert TEXT.startswith("#!/usr/bin/env bash")
    assert "set -euo pipefail" in TEXT, (
        "A half-run infrastructure script is worse than one that stops."
    )


# -- safe by default --------------------------------------------------------

def test_nothing_happens_without_APPLY():
    """Dry run is the default. Someone reading the plan should not need to be
    trusted with the subscription, and nobody should discover the blast radius
    by triggering it."""
    assert 'APPLY="${APPLY:-0}"' in TEXT
    assert 'if [[ "${APPLY}" == "1" ]]; then' in TEXT
    assert "would run:" in TEXT, "A dry run must print what it would do."


def test_every_mutating_call_goes_through_the_gate():
    """`run` is the only thing allowed to change anything. A bare `az ... update`
    would execute during a dry run, which is the one thing the dry run promises
    it will not do."""
    mutations = re.findall(
        r"^\s*(?!#)(?:run\s+)?az containerapp (ingress enable|update|secret set)",
        TEXT, re.MULTILINE,
    )
    ungated = [
        line.strip()
        for line in TEXT.splitlines()
        if re.match(r"^\s*az containerapp (ingress enable|update|secret set)", line)
    ]
    assert mutations, "expected some mutating calls to exist"
    assert not ungated, f"mutating call outside `run`: {ungated}"


# -- secrets ----------------------------------------------------------------

def test_no_secret_is_ever_printed():
    """A deploy log is read by more people than a database password should be."""
    for forbidden in (
        "echo ${POSTGRES_PASSWORD",
        "echo $POSTGRES_PASSWORD",
        'echo "${PGPASS',
        "echo ${DB_URL",
        'echo "${DB_URL}"',
    ):
        assert forbidden not in TEXT, f"prints a secret: {forbidden}"
    # The one place a URL is echoed masks its credentials.
    assert "${RD_URL//:*@/:***@}" in TEXT


def test_values_are_passed_as_secretrefs_not_inline_env_vars():
    """An inlined `--set-env-vars DATABASE_URL=postgres://user:pw@...` is stored
    in the container app's revision spec in plaintext, readable by anyone with
    read access to the resource."""
    assert "az containerapp secret set" in TEXT
    assert "DATABASE_URL=secretref:database-url" in TEXT
    assert "REDIS_URL=secretref:redis-url" in TEXT
    assert not re.search(r"--set-env-vars[^\n]*DATABASE_URL=postgresql", TEXT), (
        "connection string inlined into an env var"
    )


# -- it must not fall behind the compose file --------------------------------

def _compose_services() -> set[str]:
    if not COMPOSE.exists():
        # The API container mounts only src/, scripts/ and alembic/, so this
        # lint cannot run there. It DOES run in CI, which checks the repo out
        # whole -- skipping loudly beats adding a permanent red test that
        # everyone learns to ignore.
        pytest.skip(
            "docker-compose.aca.yml is not in this checkout "
            f"({COMPOSE}); this lint runs in CI"
        )
    text = COMPOSE.read_text(encoding="utf-8")
    body = text.split("services:", 1)[1]
    return set(re.findall(r"^  ([a-z][a-z0-9_-]*):", body, re.MULTILINE))


def test_it_knows_every_service_the_compose_file_deploys():
    """`docker-compose.aca.yml` is where a new dependency is added, and it will
    be added with a compose hostname that resolves to nothing in ACA. A service
    this script has never heard of is the next instance of the bug it exists to
    fix."""
    known = _compose_services()
    assert known, "could not parse services out of docker-compose.aca.yml"
    for svc in sorted(known):
        assert f'$(app {svc})' in TEXT, (
            f"docker-compose.aca.yml deploys {svc!r} and aca_configure.sh does "
            "not resolve its app name -- add it, or say why it needs no wiring."
        )


@pytest.mark.parametrize(("var", "why"), [
    ("DATABASE_URL", "nothing works without it"),
    ("DATABASE_URL_SYNC", "alembic uses the sync driver"),
    ("REDIS_URL", "sessions, rate limits, every Celery job"),
    ("NATS_URL", "unused today (ADR-002) but must not point at a dead host"),
    ("MEILI_HOST", "search degrades silently otherwise"),
    ("S3_ENDPOINT", "documents fail to upload"),
    ("API_UPSTREAM", "the frontend cannot reach the API without it"),
    ("API_SCHEME", "ACA app-to-app traffic is https, not http"),
])
def test_every_setting_the_compose_file_hardcodes_is_rewritten(var, why):
    """Each of these is hardcoded to a docker-compose hostname in the compose
    file. Missing one means that dependency is still pointed at a name ACA
    cannot resolve, and the failure is silent until someone uses the feature."""
    assert var in TEXT, f"{var} not rewritten -- {why}"


def test_the_frontend_demo_panel_is_closed():
    """`SHOW_DEMO_CREDENTIALS` is a RUNTIME flag, so APP_ENV=production does not
    hide it. An internet-facing deploy showing one-click demo logins is its own
    problem."""
    assert "SHOW_DEMO_CREDENTIALS=false" in TEXT


# -- the judgements it deliberately does not make ---------------------------

def test_it_does_not_flip_APP_ENV_itself():
    """Wiring and the production guard are separate steps on purpose: doing both
    at once lands two classes of failure together and neither is diagnosable."""
    assert not re.search(r"--set-env-vars[^\n]*APP_ENV=production", TEXT)
    assert "APP_ENV=production, deliberately and on its own" in TEXT


def test_it_tells_you_the_bundled_database_is_stateless():
    """The single most consequential fact about this topology: the bundled
    postgres loses every row on restart. A configurator that quietly wires it up
    for a production deploy is complicit."""
    assert "stateless" in TEXT.lower()
    assert "EXTERNAL_DATABASE_URL" in TEXT


def test_it_distinguishes_forbidden_from_absent():
    """Reported as "does not exist" while the real error was
    AuthorizationFailed, which sends someone hunting a typo in the prefix
    instead of asking for a role assignment."""
    assert "AuthorizationFailed" in TEXT
    assert "PERMISSIONS" in TEXT


def test_it_names_the_next_steps_in_order():
    """Order matters and is not guessable: migrate needs a reachable database,
    bootstrap needs the schema, and the SSO settings are not covered by the
    config guard, so a deploy that stops here looks finished and cannot log in."""
    for step in ("check_deploy.py", "bootstrap_prod.py",
                 "ENTRA_REDIRECT_URI", "FRONTEND_BASE_URL"):
        assert step in TEXT, f"the follow-on steps omit {step}"

# -- copied from a WORKING deployment, not reasoned about -------------------
# rg-staffmind-dev (env happymoss-a5056f38) is healthy: postgres, redis,
# meilisearch, minio and schema all ok, and its frontend's /api proxy works.
# Its configuration is therefore evidence, and these pin the three places an
# earlier version of this script disagreed with it -- each of which fails
# QUIETLY, with everything else coming up green.

def test_east_west_http_urls_carry_no_port():
    """`http://<app>:7700` asks for port 7700 on the ACA INGRESS, which listens
    on 80/443. The working deployment uses `http://app-...-meilisearch-dev` with
    no port at all, because ACA routes by app name to that app's own
    targetPort. Getting this wrong leaves search and document storage broken
    while the health check still reports them however it likes."""
    assert 'MEILI_HOST=http://${MEILI}"' in TEXT
    assert 'S3_ENDPOINT=http://${MINIO}"' in TEXT
    assert ":7700" not in TEXT.split("MEILI_HOST")[1][:40]
    assert ":9000" not in TEXT.split("S3_ENDPOINT")[1][:40]


def test_the_frontend_is_pointed_at_the_INTERNAL_api_fqdn():
    """An app with external ingress reports its EXTERNAL fqdn in
    `ingress.fqdn`. Using that sends frontend->api traffic out to the public
    edge and back -- it works, which is why it would have survived review. The
    working deployment uses the `.internal.` form against an
    externally-ingressed api app."""
    # Guard the ENV VAR assignment, not the local variable: `API_UPSTREAM=
    # "${API_FQDN}"` is legitimate in the already-internal branch, where the
    # app reports its own `.internal.` name.
    assert '"API_UPSTREAM=${API_FQDN}"' not in TEXT, (
        "passes the raw ingress FQDN -- external east-west traffic"
    )
    assert '${API_FQDN/./.internal.}' in TEXT
    assert 'API_UPSTREAM=${API_UPSTREAM}' in TEXT


def test_an_already_internal_fqdn_is_not_mangled():
    """An app whose ingress is internal already reports `.internal.` itself.
    Inserting a second one would produce a hostname nothing serves -- the exact
    failure being fixed."""
    assert '"${API_FQDN}" == *".internal."*' in TEXT


@pytest.mark.parametrize(("given", "expected"), [
    ("app-x-api-dev.happymoss-a5056f38.centralindia.azurecontainerapps.io",
     "app-x-api-dev.internal.happymoss-a5056f38.centralindia.azurecontainerapps.io"),
    ("app-x-api-dev.internal.happymoss-a5056f38.centralindia.azurecontainerapps.io",
     "app-x-api-dev.internal.happymoss-a5056f38.centralindia.azurecontainerapps.io"),
    ("ca-val-crm-api-sandbox.blackriver-f3aafbb5.eastus2.azurecontainerapps.io",
     "ca-val-crm-api-sandbox.internal.blackriver-f3aafbb5.eastus2.azurecontainerapps.io"),
])
def test_the_internal_form_derivation(given, expected):
    """The transform itself, run through bash so the test exercises the same
    substitution the script does rather than a Python approximation of it."""
    import subprocess

    script = (
        'f="$1"; '
        'if [[ "$f" == *".internal."* ]]; then echo "$f"; '
        'else echo "${f/./.internal.}"; fi'
    )
    out = subprocess.run(["bash", "-c", script, "_", given],
                         capture_output=True, text=True, check=True)
    assert out.stdout.strip() == expected

# -- headless apps: found in a real environment, not reasoned about ----------
# `beat` in rg-staffmind-dev sat at Failed with 558 restarts and
# ContainerBackOff, while its own log showed Celery beat starting cleanly and
# dispatching tasks every 30s -- for about four minutes, then killed. It had HTTP
# ingress on :8000 and a scheduler listens on no port, so ACA's probe could never
# pass. Of the 16 beat_schedule entries only the short-interval ones ever got a
# chance; the 04:45 revenue snapshot and 05:15 autonomous-ops cycle never fired.

def test_worker_and_beat_have_their_ingress_removed():
    assert "az containerapp ingress disable" in TEXT
    for var in ("${WORKER}", "${BEAT}"):
        assert var in TEXT.split("1b. Headless apps")[1][:900], (
            f"{var} is not covered by the headless-app step"
        )


def test_the_api_and_frontend_keep_their_ingress():
    """They DO serve HTTP. A script that disabled ingress on the api would take
    the whole product offline, which is a worse outcome than the bug it fixes."""
    disable_block = TEXT.split("1b. Headless apps")[1].split("# `migrate`")[0]
    assert "${API}" not in disable_block
    assert "${FRONTEND}" not in disable_block


def test_an_already_headless_app_is_left_alone():
    """Idempotence: `ingress disable` on an app with no ingress is an error, and
    a deploy step that fails on a no-op cannot be run twice."""
    assert "already headless" in TEXT
    assert 'if [[ -z "${cur}" || "${cur}" == "None" ]]; then' in TEXT


def test_migrate_is_reported_and_not_touched():
    """It is a one-shot deployed as a long-running app, so ACA can only read it
    as failed. Converting it to a Job is a create/delete, not a setting -- not
    something a wiring script should do unasked."""
    assert "ACA Job" in TEXT
    block = TEXT.split("# `migrate` cannot be fixed here")[1][:700]
    assert "ingress disable -n \"${MIGRATE}\"" not in TEXT
    assert "runningState" in block, "must at least report its state"


def test_the_header_lists_the_steps_it_actually_performs():
    """The numbered list at the top is the first thing anyone reads. It had two
    step 4s after the headless step was inserted."""
    import re

    nums = [int(m) for m in re.findall(r"^#   (\d+)\. ", TEXT, re.MULTILINE)]
    assert nums == sorted(set(nums)), f"duplicated or out-of-order steps: {nums}"
    assert nums == list(range(1, len(nums) + 1)), f"not 1..n: {nums}"

# -- the compose file's per-service env blocks ------------------------------


def _env_blocks() -> dict[str, str]:
    """The env block of each service in docker-compose.aca.yml."""
    if not COMPOSE.exists():
        pytest.skip(f"docker-compose.aca.yml not in this checkout ({COMPOSE})")
    body = COMPOSE.read_text(encoding="utf-8").split("services:", 1)[1]
    parts = re.split(r"^  ([a-z][a-z0-9_-]*):", body, flags=re.MULTILINE)
    return {parts[i]: parts[i + 1] for i in range(1, len(parts) - 1, 2)}


def test_the_worker_has_an_llm_provider():
    """It had ANTHROPIC_API_KEY but no LLM_PROVIDER, so it fell back to the config
    default -- `mock` -- and every BACKGROUND LLM task (Scribe, autonomous ops,
    deal reassessment) produced fabricated output on any deploy where the
    production guard does not fire."""
    block = _env_blocks()["worker"]
    assert re.search(r"^\s*LLM_PROVIDER:", block, re.MULTILINE), (
        "worker has no LLM_PROVIDER -- it defaults to 'mock' (src/core/config.py)"
    )
