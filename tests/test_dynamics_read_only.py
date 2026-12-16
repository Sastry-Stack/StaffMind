"""Dynamics 365 is READ-ONLY from this application. Guardrail + tombstone.

Org instruction 2026-08-20, verbatim: "strict guardrails — don't create or
update or delete anything in D365, you can do only read, and push the data to
our local."

The connector was already read-only in practice: one POST to get an OAuth token,
GETs for everything else. But that was a property of the code as written, not a
guarantee — anyone adding a write later would have met no resistance, and the
review that caught it would have to be a human one.

So there are three layers, and this file guards the two that live in code:

  1. `_assert_read_only` refuses any non-GET aimed at the Dynamics host before
     the socket opens. Checked behaviourally below.
  2. `_dynamics_request` is the ONLY door to that host, so the check cannot be
     bypassed by calling httpx directly. Checked structurally below — a new
     `client.post(...)` in that module fails this file.

The third layer is not ours and matters more: the app registration's Dataverse
security role should grant READ only. Code can be edited; a server-side
permission cannot be talked round by our code at all.
"""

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


# ── behaviour ───────────────────────────────────────────────────────────────


def test_reading_from_dynamics_is_allowed():
    assert _assert_read_only("GET", _TENANT) is None
    assert _assert_read_only("get", _TENANT) is None


@pytest.mark.parametrize(
    "method", ["POST", "PATCH", "PUT", "DELETE", "MERGE", "post", "patch"],
)
def test_every_writing_method_is_refused(method):
    """Nothing this application does may change a record in Dynamics."""
    with pytest.raises(DynamicsWriteAttempted) as err:
        _assert_read_only(method, _TENANT)
    # The message has to say what was refused and what to do instead, or the
    # next person reads it as a bug rather than a policy.
    assert "READ-ONLY" in str(err.value)
    assert method.upper() in str(err.value)


def test_the_oauth_token_request_is_the_one_permitted_post():
    """It targets the IDENTITY host and reads a token; it changes no StaffMind data.
    Allowed by host, not by URL prefix, so a write cannot smuggle itself in by
    naming a Dynamics endpoint that happens to look like a login URL."""
    assert _assert_read_only("POST", _IDENTITY) is None
    with pytest.raises(DynamicsWriteAttempted):
        _assert_read_only(
            "POST",
            "https://pinacca.crm.dynamics.com/api/data/v9.2/"
            "accounts?pretend=login.microsoftonline.com",
        )


def test_a_secret_never_reaches_the_refusal_message():
    """The refusal names the URL, and a URL can carry a token in its query. The
    message keeps the path and drops the query for exactly that reason."""
    with pytest.raises(DynamicsWriteAttempted) as err:
        _assert_read_only("DELETE", _TENANT + "?access_token=super-secret")
    assert "super-secret" not in str(err.value)


# ── structure: the check cannot be bypassed ─────────────────────────────────


def test_the_module_makes_no_direct_write_call():
    """A tombstone. `_dynamics_request` is the only door to the Dynamics host,
    so a raw `client.post(...)` anywhere in this module is a hole in the
    guardrail — it would skip `_assert_read_only` entirely.

    Mirrors the precedent `claim.py` set: outbound writes live in their own
    module with a no-write tombstone over the read-only one.
    """
    # No verb-specific call at all: those bypass the check entirely.
    verbs = re.findall(r"\bclient\.(post|patch|put|delete)\s*\(", _SOURCE)
    assert not verbs, (
        "dynamics_odata.py must route every request through _dynamics_request; "
        f"found direct client.{{{', '.join(sorted(set(verbs)))}}} calls"
    )
    # `client.request(...)` is the door itself, so it may appear EXACTLY once,
    # and only inside `_dynamics_request` — the function that checks first.
    assert _SOURCE.count("client.request(") == 1
    door = _SOURCE.split("async def _dynamics_request", 1)[1].split("\nasync def ", 1)[0]
    assert "client.request(" in door
    assert "_assert_read_only(method, url)" in door


def test_no_write_verbs_appear_in_any_odata_query():
    """Dataverse actions and functions are invoked by name in the URL path
    (`/Merge`, `/CreateOrUpdate`, `$batch`). None belongs in a read connector,
    and `$batch` in particular can carry writes inside a single POST."""
    for forbidden in ("$batch", "/Merge", "CreateOrUpdate", "Associate", "Disassociate"):
        assert forbidden not in _SOURCE, f"{forbidden} has no place in a read-only connector"


def test_only_the_migration_service_reaches_for_this_connector():
    """A read connector wired to a schedule or a webhook stops being a one-time
    migration tool. The module's own docstring says "never wire it to a schedule
    or a webhook" — this checks the codebase still agrees."""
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
