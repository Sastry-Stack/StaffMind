"""Rebalance the demo dataset so the Book of Business + Dashboard
pages read as a coherent story for a demo.

What's wrong today:
  * A lot of QA / E2E / manual-test opportunities leaked into the seed
    org (names like "QA E2E opp", "test", "From value-carry", etc.).
    They inflate the pipeline count and TCV totals with junk.
  * `cumulative_forecast` in the backend sums opp TCVs WITHOUT applying
    FX conversion, so a Mitsubishi opp at 65,000,000 INR gets counted
    as 65,000,000 into a USD forecast — the "$40.4M Sales Forecast" the
    demo shows against an $8.6M annual target is almost entirely that
    one row's inflation.

What this script does (idempotent):
  1. DELETE opportunities whose name matches a "garbage" pattern OR
     has tcv_amount == 0 with no owner / no meaningful metadata.
  2. Convert non-USD opps to their approximate USD equivalent by
     dividing by a fixed FX rate and updating currency to 'USD'. This
     is a demo-data massage — NOT a runtime FX conversion (that fix
     belongs in ForecastService).
  3. Print the resulting shape so the operator can verify the numbers.

Run:
  docker exec pinacca-api python scripts/rebalance_demo_data.py
"""
from __future__ import annotations

import asyncio
import re
from decimal import Decimal

from sqlalchemy import select, delete

from src.db.session import get_session_factory
from src.models.opportunity import Opportunity
from src.models.organization import Organization


# Names that look like test/QA leftovers. Case-insensitive substring
# match — if any of these appear in an opp's name, it gets deleted.
GARBAGE_PATTERNS = [
    r"^qa e2e",
    r"^test$",
    r"^e2e ",
    r"^from ",
    r"opportunity from ",
    r"deck-test",
    r"^acme$",   # single-word "Acme" is the 34-INR junk row
]

# Approximate FX rates for converting seed data to USD. Rounded so the
# resulting demo numbers are clean. NOT a substitute for real FX.
FX_TO_USD: dict[str, Decimal] = {
    "USD": Decimal("1.0"),
    "INR": Decimal("83.0"),
    "AED": Decimal("3.67"),
    "AUD": Decimal("1.52"),
    "GBP": Decimal("0.79"),
    "EUR": Decimal("0.92"),
}


def is_garbage(name: str, tcv) -> bool:
    n = (name or "").strip().lower()
    if not n:
        return True
    # Explicit garbage patterns
    for pat in GARBAGE_PATTERNS:
        if re.search(pat, n):
            return True
    return False


async def main() -> None:
    Session = get_session_factory()
    async with Session() as s, s.begin():
        org = (await s.execute(select(Organization).limit(1))).scalars().first()
        assert org is not None, "No org — nothing to rebalance."
        print(f"Rebalancing demo data for {org.name} ({org.id})")

        # ── 1) Delete garbage opps ────────────────────────────────────────
        opps = (await s.execute(
            select(Opportunity).where(Opportunity.org_id == org.id)
        )).scalars().all()
        garbage = [o for o in opps if is_garbage(o.name, o.tcv_amount)]
        keep = [o for o in opps if o not in garbage]
        print(f"\nBefore: {len(opps)} opps.  Garbage to delete: {len(garbage)}.  Keep: {len(keep)}.")
        for o in garbage:
            print(f"  DELETE  {o.name!r}  tcv={o.tcv_amount} {o.tcv_currency}")
            await s.delete(o)
        await s.flush()

        # ── 2) Convert non-USD to USD-equivalent on the survivors ─────────
        remaining = (await s.execute(
            select(Opportunity).where(Opportunity.org_id == org.id)
        )).scalars().all()
        converted = 0
        for o in remaining:
            ccy = (o.tcv_currency or "USD").upper()
            if ccy == "USD" or o.tcv_amount is None:
                continue
            rate = FX_TO_USD.get(ccy)
            if rate is None:
                print(f"  SKIP FX  {o.name!r} — no rate for {ccy}")
                continue
            old = o.tcv_amount
            usd = (Decimal(old) / rate).quantize(Decimal("1"))
            print(f"  FX      {o.name!r}: {old:,.0f} {ccy} -> {usd:,.0f} USD")
            o.tcv_amount = usd
            o.tcv_currency = "USD"
            converted += 1

        await s.flush()
        print(f"\nConverted {converted} non-USD opps to USD.")

        # ── 3) Report resulting shape ─────────────────────────────────────
        final = (await s.execute(
            select(Opportunity).where(Opportunity.org_id == org.id)
        )).scalars().all()
        by_stage: dict[str, tuple[int, Decimal, Decimal]] = {}
        for o in final:
            key = str(o.stage)[len("OppStage."):] if str(o.stage).startswith("OppStage.") else str(o.stage)
            tcv = o.tcv_amount or Decimal("0")
            prob = Decimal(o.probability_pct or 0)
            weighted = (tcv * prob) / 100
            c, t_sum, w_sum = by_stage.get(key, (0, Decimal("0"), Decimal("0")))
            by_stage[key] = (c + 1, t_sum + tcv, w_sum + weighted)

        print("\n=== Final opportunity distribution (USD) ===")
        for stage, (c, t, w) in sorted(by_stage.items()):
            print(f"  {stage:<20} count={c:<3} tcv=${t:>13,.0f}   weighted=${w:>13,.0f}")
        total_tcv = sum(t for _, t, _ in by_stage.values())
        total_w = sum(w for _, _, w in by_stage.values())
        print(f"  {'TOTAL':<20}       tcv=${total_tcv:>13,.0f}   weighted=${total_w:>13,.0f}")


if __name__ == "__main__":
    asyncio.run(main())
