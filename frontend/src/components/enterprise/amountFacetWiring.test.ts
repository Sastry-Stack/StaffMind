/**
 * The amount filter is wired the same way on every grid — asserted against the
 * SOURCE, not a mirror of it.
 *
 * Why source-level: the three grids each own a `toApiParams` that is used for
 * BOTH the page fetch and the export, so a grid that forgets to translate its
 * amount facet does not throw — it silently shows and exports the unfiltered
 * list while the toolbar chip claims a filter is applied. That is the exact
 * failure mode the KPI-drill bug had (see OpportunitiesGrid.drills.test.ts),
 * and it is invisible to a unit test that re-implements the transform: a mirror
 * only ever tests the mirror.
 *
 * These read the real files and check four things per grid:
 *   1. it declares its facet key as a named constant (no bare string keys, so
 *      the facet array and the decode cannot drift apart);
 *   2. its `toApiParams` derives BOTH bounds from `decodeAmount`;
 *   3. the facet is actually in the `facets={[...]}` array — an undeclared key
 *      never reaches the API, because EntityGrid only forwards declared facets;
 *   4. it does NOT parse the facet string itself (rule 12: one decoder).
 *
 * Same technique as EntityGrid.savedViews.test.tsx, which reads EntityGrid.tsx
 * as a string to pin its apply/read contract.
 */
import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const read = (rel: string) => readFileSync(resolve(__dirname, '..', '..', rel), 'utf8');

const GRIDS = [
  {
    name: 'OpportunitiesGrid',
    file: 'components/opportunities/OpportunitiesGrid.tsx',
    keyConst: 'TCV_FACET_KEY',
    facetConst: 'TCV_FACET',
    params: ['tcv_min', 'tcv_max'],
  },
  {
    name: 'LeadsGrid',
    file: 'components/leads/LeadsGrid.tsx',
    keyConst: 'VALUE_FACET_KEY',
    facetConst: 'VALUE_FACET',
    params: ['value_min', 'value_max'],
  },
  {
    name: 'AccountsGrid',
    file: 'components/accounts/AccountsGrid.tsx',
    keyConst: 'REVENUE_FACET_KEY',
    facetConst: 'REVENUE_FACET',
    params: ['revenue_min', 'revenue_max'],
  },
];

describe('amount filter wiring', () => {
  GRIDS.forEach(({ name, file, keyConst, facetConst, params }) => {
    describe(name, () => {
      const src = read(file);

      it('declares its facet key as a named constant', () => {
        expect(src).toContain(`const ${keyConst} =`);
      });

      it('derives BOTH API bounds from the shared decoder', () => {
        const [min, max] = params;
        expect(src).toMatch(
          new RegExp(`${min}:\\s*decodeAmount\\(facets\\[${keyConst}\\]\\)\\.min`),
        );
        expect(src).toMatch(
          new RegExp(`${max}:\\s*decodeAmount\\(facets\\[${keyConst}\\]\\)\\.max`),
        );
      });

      it('mounts the facet in the array EntityGrid actually forwards', () => {
        // EntityGrid lifts values out of `facetValues` for DECLARED facet keys
        // only, so a facet that exists but is not listed here round-trips into
        // state and then never reaches the server.
        const arr = src.match(/facets=\{\[([^\]]*)\]\}/);
        expect(arr, `${name} has no facets={[...]} array`).not.toBeNull();
        expect(arr?.[1]).toContain(facetConst);
      });

      it('does not parse the facet string itself', () => {
        // One decoder (rule 12). A grid that splits the string locally is a
        // second implementation that will disagree with the first eventually.
        expect(src).not.toContain("split(':')");
      });

      it('renders the ONE shared control, not a local input', () => {
        expect(src).toContain('<AmountFacet');
      });
    });
  });

  it('keeps every grid on the same decoder', () => {
    // If a fourth grid gains a money filter, it joins this list; if someone
    // clones the decoder instead, this catches the import going missing.
    GRIDS.forEach(({ name, file }) => {
      const src = read(file);
      expect(src, `${name} must import the shared decoder`).toMatch(
        /decodeAmount/,
      );
    });
  });

  it('the decoder and the control live in ONE module', () => {
    // The encode/decode pair sits beside the control deliberately: the wire
    // shape and the affordance that produces it change together.
    const facet = read('components/enterprise/AmountFacet.tsx');
    expect(facet).toContain('export function encodeAmount');
    expect(facet).toContain('export function decodeAmount');
    const barrel = read('components/enterprise/index.ts');
    expect(barrel).toContain('AmountFacet');
    expect(barrel).toContain('decodeAmount');
  });
});

describe('probability filter wiring', () => {
  const grid = read('components/opportunities/OpportunitiesGrid.tsx');

  it('declares its own facet key, separate from the TCV one', () => {
    expect(grid).toContain("const PROB_FACET_KEY = 'prob_range'");
    expect(grid).toContain("const TCV_FACET_KEY = 'tcv_range'");
  });

  it('derives both probability bounds from the shared decoder', () => {
    expect(grid).toMatch(/prob_min:\s*decodeAmount\(facets\[PROB_FACET_KEY\]\)\.min/);
    expect(grid).toMatch(/prob_max:\s*decodeAmount\(facets\[PROB_FACET_KEY\]\)\.max/);
  });

  it('mounts it and renders it as a PERCENT, not as money', () => {
    const arr = grid.match(/facets=\{\[([^\]]*)\]\}/);
    expect(arr?.[1]).toContain('PROB_FACET');
    expect(grid).toMatch(/format="percent"/);
  });

  it('carries the closed-deal warning rather than the money footnote', () => {
    // probability_pct is NOT NULL, so the money note ("rows with no amount are
    // excluded") would be a false statement here.
    expect(grid).toContain('PROB_NOTE');
    expect(grid).toMatch(/Won deals sit at 100%/);
  });

  it('the High Probability chip filters the SERVER, with open_only', () => {
    // Before probability was a query param this chip was board-only: its count
    // came from a server aggregate over the whole org while its filter ran
    // client-side over a page_size:200 fetch. Now it maps to real facets — and
    // it must carry open_only, because close_won pins probability to 100 so the
    // bound alone would drag in every win ever recorded.
    const page = read('pages/Opportunities.tsx');
    expect(page).toMatch(/f === 'high_prob'/);
    expect(page).toMatch(/prob_range: `gte:\$\{HIGH_PROB_MIN\}`/);
    expect(page).toMatch(/open_only: 'true'/);
  });
});


describe('closed-amount filter wiring', () => {
  const grid = read('components/opportunities/OpportunitiesGrid.tsx');

  it('declares its own facet key, separate from TCV and probability', () => {
    // Three range facets on one grid now. A shared key would make two controls
    // overwrite each other silently — the toolbar would show a chip for one
    // while the server received the other.
    expect(grid).toContain("const BOOKED_FACET_KEY = 'booked_range'");
    expect(grid).toContain("const TCV_FACET_KEY = 'tcv_range'");
    expect(grid).toContain("const PROB_FACET_KEY = 'prob_range'");
  });

  it('derives both closed-amount bounds from the shared decoder', () => {
    expect(grid).toMatch(
      /booked_min:\s*decodeAmount\(facets\[BOOKED_FACET_KEY\]\)\.min/,
    );
    expect(grid).toMatch(
      /booked_max:\s*decodeAmount\(facets\[BOOKED_FACET_KEY\]\)\.max/,
    );
  });

  it('mounts it in the array EntityGrid actually forwards', () => {
    const arr = grid.match(/facets=\{\[([^\]]*)\]\}/);
    expect(arr?.[1]).toContain('BOOKED_FACET');
  });

  it('renders as MONEY and keeps the currency spread', () => {
    const start = grid.indexOf('const BOOKED_FACET =');
    expect(start).toBeGreaterThan(-1);
    const block = grid.slice(start, start + 1200);
    // Not percent — `won_amount` is an amount.
    expect(block).not.toContain('format="percent"');
    // `won_currency` is per deal, so the control must NAME the currencies it
    // compares across instead of implying one, exactly as Expected TCV does.
    expect(block).toContain('currencyMix={currencyMix}');
  });

  it('APPENDS its caveat instead of replacing the money footnote', () => {
    const start = grid.indexOf('const BOOKED_FACET =');
    const block = grid.slice(start, start + 1200);
    // `note` would override the "compared as entered / no amount excluded"
    // sentence, which is still TRUE here — unlike probability, where the
    // default footnote is a false statement and the override is correct.
    expect(block).toContain('noteExtra={BOOKED_NOTE}');
    expect(block).not.toMatch(/\snote=\{BOOKED_NOTE\}/);
  });

  it('warns that the filter narrows to won deals', () => {
    // This is the one range facet that changes the POPULATION, not just the
    // value window. Without the warning a user filtering ">= 100k" and seeing
    // their open pipeline vanish reads it as a bug.
    expect(grid).toContain('BOOKED_NOTE');
    expect(grid).toMatch(/Shows won deals only/);
    // ...and that an uncaptured win is matched on its estimate — the figure
    // the column already shows muted as "est.".
    expect(grid).toMatch(/pursuit estimate/);
  });

  it('the control supports appending without a second currency sentence', () => {
    const facet = read('components/enterprise/AmountFacet.tsx');
    expect(facet).toContain('noteExtra');
    // Rule 12: ONE place knows the currency spread. If a caller ever inlines
    // "compared as entered" into its own note string, that copy will drift the
    // first time the FX rule changes.
    const callers = [
      'components/opportunities/OpportunitiesGrid.tsx',
      'components/leads/LeadsGrid.tsx',
      'components/accounts/AccountsGrid.tsx',
    ];
    callers.forEach((f) => {
      expect(read(f), `${f} must not restate the FX caveat`)
        .not.toMatch(/compared as entered/i);
    });
  });
});
