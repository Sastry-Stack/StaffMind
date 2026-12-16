/**
 * The "Closed Amount" grid column — asserted against the SOURCE.
 *
 * The captured closed-won amount (RD §H, migration 0071) exists so the product
 * stops reporting the pursuit estimate as the outcome. A capture the seller
 * cannot SEE on the list they work from is not an intake — it is a database
 * column — so the grid column is part of the feature, not decoration.
 *
 * Source-level, in the same spirit as `enterprise/amountFacetWiring.test.ts`:
 * the column is a JSX cell renderer whose failure modes are all "renders a
 * plausible number that means something else". A mirrored unit test could not
 * catch the four things that actually matter, because a mirror only ever tests
 * the mirror:
 *
 *   1. the sort key is `booked` (the COALESCE), NOT `won_amount` — sorting on
 *      the raw column files every uncaptured win under NULL while the cell
 *      shows a real number, which reads as a broken table;
 *   2. all THREE fields leave in the export, `won_amount_source` included — a
 *      bare figure cannot be judged without knowing who stated it;
 *   3. the cell branches on `wonAmount !== undefined`, never on truthiness —
 *      `0` is a legitimate captured amount (a win booked at nothing is a real,
 *      reportable event) and `!o.wonAmount` would silently relabel it as an
 *      estimate;
 *   4. Expected TCV is left alone — the estimate must survive the close, which
 *      is the entire reason the captured amount is a separate column.
 */
import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const GRID = readFileSync(
  resolve(__dirname, 'OpportunitiesGrid.tsx'),
  'utf8',
);

/** The column's object literal, sliced out so assertions cannot accidentally
 *  match some other column's text elsewhere in a 900-line file. */
const columnBlock = (): string => {
  const start = GRID.indexOf("key: 'booked'");
  expect(start, 'no Closed Amount column in OpportunitiesGrid').toBeGreaterThan(-1);
  // Up to the next column's `key:` declaration at the same nesting.
  const rest = GRID.slice(start + 1);
  const end = rest.indexOf("\n      key: '");
  return end === -1 ? rest : rest.slice(0, end);
};

describe('Opportunities grid — Closed Amount column', () => {
  it('exists and is visible without opening the column picker', () => {
    const block = columnBlock();
    expect(block).toContain("header: 'Closed Amount'");
    // A closed amount nobody can find is not an intake. If this column is ever
    // made default-hidden it should be a deliberate decision that also updates
    // this test, not a quiet default.
    expect(block).not.toContain('defaultHidden');
  });

  it('sorts on the COALESCE, not on the raw captured column', () => {
    const block = columnBlock();
    expect(block).toContain("sortKey: 'booked'");
    // `won_amount` as a sort key would disagree with the cell: uncaptured wins
    // display their estimate but would sort as NULL.
    expect(block).not.toContain("sortKey: 'won_amount'");
  });

  it('exports the amount, its currency AND its provenance', () => {
    const block = columnBlock();
    expect(block).toMatch(/exportField:\s*\[[^\]]*'won_amount'/);
    // Currency: a deal can contract in a currency it was not pursued in, so a
    // bare amount in the file is ambiguous.
    expect(block).toMatch(/exportField:\s*\[[^\]]*'won_currency'/);
    // Provenance: the difference between a figure a human typed and one an
    // executed contract stated is the difference between a number you can act
    // on and one you have to go and check.
    expect(block).toMatch(/exportField:\s*\[[^\]]*'won_amount_source'/);
  });

  it('tests wonAmount for undefined, never for truthiness', () => {
    const block = columnBlock();
    // `0` is a real captured amount. `!o.wonAmount` or `o.wonAmount ?` would
    // route a zero-value win into the "no amount captured" branch and label a
    // stated outcome as an estimate.
    expect(block).toContain('o.wonAmount !== undefined');
    expect(block).not.toMatch(/!o\.wonAmount\b/);
  });

  it('renders nothing closed for an OPEN deal', () => {
    const block = columnBlock();
    // Not a zero and not the estimate: either would read as an outcome that
    // has not happened yet.
    expect(block).toContain('isOpen(o)');
    expect(block).toContain("o.stage === 'closed_lost'");
  });

  it('marks an uncaptured win as an estimate rather than leaving it blank', () => {
    const block = columnBlock();
    // The deal DID contribute revenue (the resolver falls back to the
    // estimate), so a blank cell would be a lie by omission — but an unmarked
    // number would claim an outcome nobody stated. Muted + "est." is the only
    // honest rendering, and the title says why.
    expect(block).toContain('est.');
    expect(block).toContain('text-muted-foreground');
    expect(block).toMatch(/title="No closed amount was captured/);
  });

  it('leaves Expected TCV showing the pursuit estimate', () => {
    // The whole point of a separate column. If Expected TCV ever starts
    // resolving through the captured amount, the estimate becomes unreadable
    // from this grid and "what did we think vs what did we win" is gone.
    const tcvStart = GRID.indexOf("key: 'tcv'");
    expect(tcvStart).toBeGreaterThan(-1);
    const tcvBlock = GRID.slice(tcvStart, tcvStart + 900);
    expect(tcvBlock).toContain("header: 'Expected TCV'");
    expect(tcvBlock).toContain('o.value');
    expect(tcvBlock).not.toContain('wonAmount');
  });
});

describe('the adapter feeds the column honestly', () => {
  const ADAPTERS = readFileSync(
    resolve(__dirname, '..', '..', 'lib', 'api', 'adapters.ts'),
    'utf8',
  );

  it('maps a missing won_amount to undefined, not 0', () => {
    // `num(r.won_amount, 0)` on an absent field would coerce every
    // pre-0071 win to a captured zero, and the grid would print "$0" for
    // deals that booked real revenue. This is the single most damaging
    // mistake available anywhere in this feature.
    expect(ADAPTERS).toContain('r.won_amount === null || r.won_amount === undefined');
    expect(ADAPTERS).toMatch(/wonAmount\s*=/);
  });

  it('does not invent a currency for an uncaptured amount', () => {
    // A currency beside no amount is meaningless, and filling one in would
    // make `wonAmount === undefined` harder to reason about downstream.
    expect(ADAPTERS).toContain('wonCurrency: wonAmount === undefined ? undefined');
  });
});
