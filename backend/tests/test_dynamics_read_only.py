
from __future__ import annotations

import re
from pathlib import Path

import pytest

from src.integrations.dynamics_odata import (
    DynamicsWriteAttempted,
    _assert_read_only,
)

_MODULE = Path("src/integrations/dynamics_odata.py")
_SOURCE = _MODULE.read_text(encoding="utf-8")

_IDENTITY = "https://login.microsoftonline.com/tenant-id/oauth2/v2.0/token"
_TENANT = "https://pinacca.crm.dynamics.com/api/data/v9.2/accounts"


def test_reading_from_dynamics_is_allowed():
    assert _assert_read_only("GET", _TENANT) is None
    assert _assert_read_only("get", _TENANT) is None


@pytest.mark.parametrize(
    "method", ["POST", "PATCH", "PUT", "DELETE", "MERGE", "post", "patch"],
)
def test_every_writing_method_is_refused(method):
    with pytest.raises(DynamicsWriteAttempted) as err:
        _assert_read_only(method, _TENANT)
    assert "READ-ONLY" in str(err.value)
    assert method.upper() in str(err.value)


def test_the_oauth_token_request_is_the_one_permitted_post():
    assert _assert_read_only("POST", _IDENTITY) is None
    with pytest.raises(DynamicsWriteAttempted):
        _assert_read_only(
            "POST",
            "https://pinacca.crm.dynamics.com/api/data/v9.2/"
            "accounts?pretend=login.microsoftonline.com",
        )


def test_a_secret_never_reaches_the_refusal_message():
    with pytest.raises(DynamicsWriteAttempted) as err:
        _assert_read_only("DELETE", _TENANT + "?access_token=super-secret")
    assert "super-secret" not in str(err.value)


def test_the_module_makes_no_direct_write_call():
    verbs = re.findall(r"\bclient\.(post|patch|put|delete)\s*\(", _SOURCE)
    assert not verbs, (
        "dynamics_odata.py must route every request through _dynamics_request; "
        f"found direct client.{{{', '.join(sorted(set(verbs)))}}} calls"
    )
    assert _SOURCE.count("client.request(") == 1
    door = _SOURCE.split("async def _dynamics_request", 1)[1].split("\nasync def ", 1)[0]
    assert "client.request(" in door
    assert "_assert_read_only(method, url)" in door


def test_no_write_verbs_appear_in_any_odata_query():
    for forbidden in ("$batch", "/Merge", "CreateOrUpdate", "Associate", "Disassociate"):
        assert forbidden not in _SOURCE, f"{forbidden} has no place in a read-only connector"


def test_only_the_migration_service_reaches_for_this_connector():
    callers = set()
    for path in Path("src").rglob("*.py"):
        if path.name == "dynamics_odata.py":
            continue
        text = path.read_text(encoding="utf-8")
        if "dynamics_odata" in text:
            callers.add(path.as_posix())
    assert callers <= {
        "src/services/dynamics_migration.py",
        "src/routers/migration.py",
    }, f"unexpected caller(s) of the Dynamics connector: {sorted(callers)}"
