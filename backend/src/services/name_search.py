
from __future__ import annotations

import re
from typing import Any

from sqlalchemy import func

_SEPARATORS = re.compile(r"[\s,]+")


def normalize_name_term(term: str | None) -> str:
    if not term:
        return ""
    return _SEPARATORS.sub(" ", term).strip().lower()


def _normalized_full(first: Any, last: Any) -> Any:
    joined = func.concat(first, " ", last)
    collapsed = func.regexp_replace(joined, r"\s+", " ", "g")
    return func.lower(func.trim(collapsed))


def person_name_predicate(first: Any, last: Any, term: str | None) -> Any:
    wanted = normalize_name_term(term)
    if not wanted:
        return None
    like = f"%{wanted}%"
    full = _normalized_full(first, last)
    reversed_full = _normalized_full(last, first)
    return (
        func.lower(first).like(like)
        | func.lower(last).like(like)
        | full.like(like)
        | reversed_full.like(like)
    )
