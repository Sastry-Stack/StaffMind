
from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
COMPOSE = ROOT.parent / "deploy" / "docker-compose.aca.yml"


def _read(path: Path) -> str:
    if not path.exists():
        pytest.skip(f"{path.name} is not in this checkout; this lint runs in CI")
    return path.read_text(encoding="utf-8")


@pytest.mark.parametrize(("literal", "var"), [
    ("@postgres:5432", "PG_APP_HOST"),
    ("redis://redis:6379", "REDIS_APP_HOST"),
    ("nats://nats:4222", "NATS_APP_HOST"),
    ("http://meilisearch:7700", "MEILI_APP_HOST"),
    ("http://minio:9000", "MINIO_APP_HOST"),
])
def test_no_service_host_is_hardcoded(literal, var):
    text = _read(COMPOSE)
    bare = [
        ln.strip() for ln in text.splitlines()
        if literal in ln and "${" not in ln and not ln.strip().startswith("#")
    ]
    assert not bare, f"hardcoded {literal!r}; use ${{{var}:-...}}: {bare}"
    assert var in text, f"{var} is never read by the compose file"


@pytest.mark.parametrize(("var", "default"), [
    ("PG_APP_HOST", "postgres"),
    ("REDIS_APP_HOST", "redis:6379"),
    ("NATS_APP_HOST", "nats:4222"),
    ("MEILI_APP_HOST", "meilisearch:7700"),
    ("MINIO_APP_HOST", "minio:9000"),
])
def test_each_default_preserves_docker_compose_behaviour(var, default):
    text = _read(COMPOSE)
    assert f"${{{var}:-{default}}}" in text, (
        f"{var} must default to {default!r} so compose behaviour is unchanged"
    )


def test_the_meili_and_minio_hosts_take_no_port_in_aca():
    text = _read(COMPOSE)
    for var in ("MEILI_APP_HOST", "MINIO_APP_HOST"):
        assert f"http://${{{var}:-" in text, (
            f"{var} must sit inside the URL so its value can carry, or omit, "
            "the port"
        )
        assert f"${{{var}}}:" not in text, (
            f"{var} is followed by a literal port -- an ACA value could then "
            "never omit it"
        )
    assert "no port" in text.lower() or "NO PORT" in text, (
        "the file must say why the port is absent, or someone will add it back"
    )
