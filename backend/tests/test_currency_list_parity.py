
from __future__ import annotations

import re
from pathlib import Path

import pytest

from src.schemas.region import _ALLOWED_CURRENCIES

_CURRENCIES_TS = (
    Path(__file__).resolve().parent.parent
    / "frontend" / "src" / "lib" / "currencies.ts"
)


def _frontend_region_codes() -> set[str]:
    src = _CURRENCIES_TS.read_text(encoding="utf-8")
    m = re.search(
        r"export const REGION_CURRENCY_CODES[^=]*=\s*\[(.*?)\]", src, re.DOTALL
    )
    assert m, (
        "REGION_CURRENCY_CODES is gone from frontend/src/lib/currencies.ts — "
        "the region pickers must keep mirroring the server allow-list."
    )
    codes = set(re.findall(r"'([A-Z]{3})'", m.group(1)))
    assert codes, "REGION_CURRENCY_CODES parsed as empty — check the parser."
    return codes


@pytest.mark.skipif(
    not _CURRENCIES_TS.exists(),
    reason="frontend/ not present (backend-only container)",
)
def test_region_currency_lists_match() -> None:
    frontend = _frontend_region_codes()
    backend = set(_ALLOWED_CURRENCIES)

    missing = backend - frontend
    extra = frontend - backend
    assert not missing, (
        f"The API accepts {sorted(missing)} but no region picker offers them — "
        f"add them to REGION_CURRENCY_CODES."
    )
    assert not extra, (
        f"The region pickers offer {sorted(extra)} but the API 422s them — "
        f"remove them from REGION_CURRENCY_CODES or add them to "
        f"_ALLOWED_CURRENCIES."
    )


@pytest.mark.skipif(
    not _CURRENCIES_TS.exists(),
    reason="frontend/ not present (backend-only container)",
)
def test_every_region_currency_has_a_display_name() -> None:
    src = _CURRENCIES_TS.read_text(encoding="utf-8")
    named = set(re.findall(r"code: '([A-Z]{3})'", src))
    unnamed = set(_ALLOWED_CURRENCIES) - named
    assert not unnamed, (
        f"{sorted(unnamed)} are API-allowed but absent from CURRENCY_OPTIONS, "
        f"so they would silently disappear from the region dropdown."
    )


def test_allow_list_is_not_accidentally_empty_or_unbounded() -> None:
    assert 10 <= len(_ALLOWED_CURRENCIES) <= 180
    assert all(re.fullmatch(r"[A-Z]{3}", c) for c in _ALLOWED_CURRENCIES)
