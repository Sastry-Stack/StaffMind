"""The ONE place a PERSON is matched by name in a keyword search.

Why this module exists (2026-12-09, from a prod report): searching the
Contacts list for "Mark Marsh" returned nothing, while searching "Mark" or
"Marsh" each returned him, and the global ⌘K search found him on the full
name. `ContactService.list` built its keyword predicate one COLUMN at a time —
``first_name ILIKE %q% OR last_name ILIKE %q% OR …`` — and no single column
holds "Mark Marsh", because the import split the name correctly. A *sloppier*
import that dumped the whole name into `first_name` would have worked.

The expression was already spelled out in three other places
(`routers/search.py`, `routers/users.py`, and an exact-match variant in
`services/base.py`), each slightly differently — which is precisely how one
of them came to be missing the full-name arm with nobody noticing. Rule 12:
one canonical implementation, consumed everywhere.

WHAT IS AND IS NOT MATCHED, deliberately:

  * first name alone, last name alone  — unchanged from before;
  * "First Last"                        — the bug this closes;
  * "Last First" and "Last, First"      — the two forms a D365 / Outlook
                                          export actually produces;
  * case, and runs of internal whitespace on EITHER side.

  * NOT fuzzy or similarity matching. A keyword box that returns near-misses
    is a different feature with a different failure mode (it cannot be
    explained to the user when it is wrong), and it is not what was reported.
  * NOT middle names, nicknames or initials. A record carrying one would need
    a column to hold it; inventing a match rule for data we do not store
    would be guessing.

The caller still ORs in whatever NON-name columns its own surface searches
(email, title, subject). Those get the RAW term, not the normalized one —
see `normalize_name_term` for why that distinction matters.
"""

from __future__ import annotations

import re
from typing import Any

from sqlalchemy import func

#: Runs of whitespace, and the comma that separates "Last, First".
_SEPARATORS = re.compile(r"[\s,]+")


def normalize_name_term(term: str | None) -> str:
    """Collapse a typed name to the form the SQL side is normalized to.

    Lowercased, commas treated as separators, runs of whitespace collapsed to
    one, trimmed. ``"  Marsh,   MARK "`` → ``"marsh mark"``.

    This is applied ONLY to the name arms of a search. The email and title
    arms keep the raw term, because a comma is not a separator there — it is
    a character that can legitimately appear in a job title ("CEO, MSMNET
    Security" is a real row in prod), and stripping it would make a title
    search silently match things the user did not type.
    """
    if not term:
        return ""
    return _SEPARATORS.sub(" ", term).strip().lower()


def _normalized_full(first: Any, last: Any) -> Any:
    """``lower(trim(collapse_ws(first || ' ' || last)))`` as a SQL expression.

    `func.concat` rather than the `||` operator on purpose: in Postgres,
    ``'a' || NULL`` is NULL, which would make the whole expression NULL — and
    therefore never match — for every contact missing a first or last name.
    `concat()` treats NULL as the empty string, so a one-named person still
    matches on the name they do have. Nameless contacts exist in this product
    by design (`test_import_currency_and_nameless_contact_live.py`).
    """
    joined = func.concat(first, " ", last)
    collapsed = func.regexp_replace(joined, r"\s+", " ", "g")
    return func.lower(func.trim(collapsed))


def person_name_predicate(first: Any, last: Any, term: str | None) -> Any:
    """A SQL predicate matching a person by any reasonable spelling of a name.

    `first` and `last` are the two name COLUMNS (any entity: a Contact's
    `first_name`/`last_name`, a Lead's captured `contact_first_name`/
    `contact_last_name`, a User's). Returns None when the term is empty, so a
    caller can simply skip it.
    """
    wanted = normalize_name_term(term)
    if not wanted:
        return None
    like = f"%{wanted}%"
    full = _normalized_full(first, last)
    # Reversed, for the "Marsh Mark" / "Marsh, Mark" export shapes. Built from
    # the same normalizer so the two arms cannot drift apart.
    reversed_full = _normalized_full(last, first)
    return (
        func.lower(first).like(like)
        | func.lower(last).like(like)
        | full.like(like)
        | reversed_full.like(like)
    )
