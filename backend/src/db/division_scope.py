
from __future__ import annotations

from sqlalchemy import event
from sqlalchemy.orm import ORMExecuteState, Session, with_loader_criteria

from src.core.division import DEFAULT_DIVISION
from src.db.base import DivisionMixin

DIVISION_KEY = "staffmind_division"


def set_session_division(session, division: str) -> None:
    target = getattr(session, "sync_session", session)
    target.info[DIVISION_KEY] = division


def adopt_division(session, division: str) -> None:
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
