
from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "aca_configure.sh"
COMPOSE = ROOT.parent / "deploy" / "docker-compose.aca.yml"

TEXT = SCRIPT.read_text(encoding="utf-8")


def test_it_exists_and_is_a_bash_script():
    assert SCRIPT.exists()
    assert TEXT.startswith("#!/usr/bin/env bash")
    assert "set -euo pipefail" in TEXT, (
        "A half-run infrastructure script is worse than one that stops."
    )


def test_nothing_happens_without_APPLY():
    assert 'APPLY="${APPLY:-0}"' in TEXT
    assert 'if [[ "${APPLY}" == "1" ]]; then' in TEXT
    assert "would run:" in TEXT, "A dry run must print what it would do."


def test_every_mutating_call_goes_through_the_gate():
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


def test_no_secret_is_ever_printed():
    for forbidden in (
        "echo ${POSTGRES_PASSWORD",
        "echo $POSTGRES_PASSWORD",
        'echo "${PGPASS',
        "echo ${DB_URL",
        'echo "${DB_URL}"',
    ):
        assert forbidden not in TEXT, f"prints a secret: {forbidden}"
    assert "${RD_URL//:*@/:***@}" in TEXT


def test_values_are_passed_as_secretrefs_not_inline_env_vars():
    assert "az containerapp secret set" in TEXT
    assert "DATABASE_URL=secretref:database-url" in TEXT
    assert "REDIS_URL=secretref:redis-url" in TEXT
    assert not re.search(r"--set-env-vars[^\n]*DATABASE_URL=postgresql", TEXT), (
        "connection string inlined into an env var"
    )


def _compose_services() -> set[str]:
    if not COMPOSE.exists():
        pytest.skip(
            "docker-compose.aca.yml is not in this checkout "
            f"({COMPOSE}); this lint runs in CI"
        )
    text = COMPOSE.read_text(encoding="utf-8")
    body = text.split("services:", 1)[1]
    return set(re.findall(r"^  ([a-z][a-z0-9_-]*):", body, re.MULTILINE))


def test_it_knows_every_service_the_compose_file_deploys():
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
    assert var in TEXT, f"{var} not rewritten -- {why}"


def test_the_frontend_demo_panel_is_closed():
    assert "SHOW_DEMO_CREDENTIALS=false" in TEXT


def test_it_does_not_flip_APP_ENV_itself():
    assert not re.search(r"--set-env-vars[^\n]*APP_ENV=production", TEXT)
    assert "APP_ENV=production, deliberately and on its own" in TEXT


def test_it_tells_you_the_bundled_database_is_stateless():
    assert "stateless" in TEXT.lower()
    assert "EXTERNAL_DATABASE_URL" in TEXT


def test_it_distinguishes_forbidden_from_absent():
    assert "AuthorizationFailed" in TEXT
    assert "PERMISSIONS" in TEXT


def test_it_names_the_next_steps_in_order():
    for step in ("check_deploy.py", "bootstrap_prod.py",
                 "ENTRA_REDIRECT_URI", "FRONTEND_BASE_URL"):
        assert step in TEXT, f"the follow-on steps omit {step}"


def test_east_west_http_urls_carry_no_port():
    assert 'MEILI_HOST=http://${MEILI}"' in TEXT
    assert 'S3_ENDPOINT=http://${MINIO}"' in TEXT
    assert ":7700" not in TEXT.split("MEILI_HOST")[1][:40]
    assert ":9000" not in TEXT.split("S3_ENDPOINT")[1][:40]


def test_the_frontend_is_pointed_at_the_INTERNAL_api_fqdn():
    assert '"API_UPSTREAM=${API_FQDN}"' not in TEXT, (
        "passes the raw ingress FQDN -- external east-west traffic"
    )
    assert '${API_FQDN/./.internal.}' in TEXT
    assert 'API_UPSTREAM=${API_UPSTREAM}' in TEXT


def test_an_already_internal_fqdn_is_not_mangled():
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
    import subprocess

    script = (
        'f="$1"; '
        'if [[ "$f" == *".internal."* ]]; then echo "$f"; '
        'else echo "${f/./.internal.}"; fi'
    )
    out = subprocess.run(["bash", "-c", script, "_", given],
                         capture_output=True, text=True, check=True)
    assert out.stdout.strip() == expected


def test_worker_and_beat_have_their_ingress_removed():
    assert "az containerapp ingress disable" in TEXT
    for var in ("${WORKER}", "${BEAT}"):
        assert var in TEXT.split("1b. Headless apps")[1][:900], (
            f"{var} is not covered by the headless-app step"
        )


def test_the_api_and_frontend_keep_their_ingress():
    disable_block = TEXT.split("1b. Headless apps")[1].split("# `migrate`")[0]
    assert "${API}" not in disable_block
    assert "${FRONTEND}" not in disable_block


def test_an_already_headless_app_is_left_alone():
    assert "already headless" in TEXT
    assert 'if [[ -z "${cur}" || "${cur}" == "None" ]]; then' in TEXT


def test_migrate_is_reported_and_not_touched():
    assert "ACA Job" in TEXT
    block = TEXT.split("# `migrate` cannot be fixed here")[1][:700]
    assert "ingress disable -n \"${MIGRATE}\"" not in TEXT
    assert "runningState" in block, "must at least report its state"


def test_the_header_lists_the_steps_it_actually_performs():
    import re

    nums = [int(m) for m in re.findall(r"^#   (\d+)\. ", TEXT, re.MULTILINE)]
    assert nums == sorted(set(nums)), f"duplicated or out-of-order steps: {nums}"
    assert nums == list(range(1, len(nums) + 1)), f"not 1..n: {nums}"


def _env_blocks() -> dict[str, str]:
    if not COMPOSE.exists():
        pytest.skip(f"docker-compose.aca.yml not in this checkout ({COMPOSE})")
    body = COMPOSE.read_text(encoding="utf-8").split("services:", 1)[1]
    parts = re.split(r"^  ([a-z][a-z0-9_-]*):", body, flags=re.MULTILINE)
    return {parts[i]: parts[i + 1] for i in range(1, len(parts) - 1, 2)}


def test_the_worker_has_an_llm_provider():
    block = _env_blocks()["worker"]
    assert re.search(r"^\s*LLM_PROVIDER:", block, re.MULTILINE), (
        "worker has no LLM_PROVIDER -- it defaults to 'mock' (src/core/config.py)"
    )
