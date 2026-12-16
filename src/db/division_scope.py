"""Division scoping — the ONE place a division becomes SQL.

HOW IT WORKS
------------
`core/deps.py` resolves the caller's division (`core/division.py`) and stores
it on the request's session as `session.info[DIVISION_KEY]`. Two session
events then do the rest, for every model that carries `DivisionMixin`:

  * READS — `do_orm_execute` adds `with_loader_criteria(DivisionMixin, ...)` to
    every ORM SELECT, UPDATE and DELETE. That reaches every list, get, count,
    join, export and search that goes through the ORM, without any of the ~70
    read sites having to know divisions exist — which is the point: a read that
    forgets to scope is exactly the bug a partition must make impossible.
  * WRITES — `before_flush` stamps a new row with the session's division when
    the caller did not set one, so a Staffing user's account is a Staffing
    account without the account service knowing why.

WHAT IT DOES NOT COVER, AND WHY THAT IS SAFE
---------------------------------------------
Raw `text()` SQL bypasses the ORM. The only raw reads of division-owned tables
in a request path are the account dedup probe (scoped explicitly, see
`AccountService.find_duplicates`) and the Dynamics importer (an admin tool
that only ever writes Services rows).

A session with NO division set — Celery jobs, migrations, the seed scripts,
tests that build services directly — is unfiltered. That is the system
actor's view, the same way `UNRESTRICTED` is its access policy: there is no
person on whose behalf to narrow anything. Request sessions ALWAYS carry one.
"""

from __future__ import annotations

from sqlalchemy import event
from sqlalchemy.orm import ORMExecuteState, Session, with_loader_criteria

from src.core.division import DEFAULT_DIVISION
from src.db.base import DivisionMixin

#: Key on `Session.info`. Read here; written only by `set_session_division`.
DIVISION_KEY = "staffmind_division"


def set_session_division(session, division: str) -> None:
    """Pin `session` (sync or async) to `division` for every later statement."""
    # An AsyncSession's `.info` IS its sync session's dict, so writing it on
    # the sync session is enough for a caller holding either object.
    target = getattr(session, "sync_session", session)
    target.info[DIVISION_KEY] = division


def adopt_division(session, division: str) -> None:
    """Pin an UNPINNED session to `division`; leave a pinned one alone.

    For background work that acts on one record — a research run, a news
    sweep — with no person behind it: the system session is unfiltered, and
    without this every row it wrote would be stamped the DEFAULT division,
    not the record's. A request session is already pinned to the caller's
    division, which can only be the record's (it could not have loaded it
    otherwise), so it is never overwritten.
    """
    if session_division(session) is None:
        set_session_division(session, division)


def session_division(session) -> str | None:
    target = getattr(session, "sync_session", session)
    return target.info.get(DIVISION_KEY)


@event.listens_for(Session, "do_orm_execute")
def _scope_to_division(state: ORMExecuteState) -> None:
    division = state.session.info.get(DIVISION_KEY)
    if division is None:
        return
    if state.is_column_load or state.is_relationship_load:
        return
    if not (state.is_select or state.is_update or state.is_delete):
        return
    state.statement = state.statement.options(
        with_loader_criteria(
            DivisionMixin,
            lambda cls: cls.division == division,
            include_aliases=True,
        )
    )


@event.listens_for(Session, "before_flush")
def _stamp_division(session: Session, flush_context, instances) -> None:
    division = session.info.get(DIVISION_KEY) or DEFAULT_DIVISION
    for obj in session.new:
        if isinstance(obj, DivisionMixin) and getattr(obj, "division", None) is None:
            obj.division = division
