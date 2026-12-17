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
        const arr = src.match(/facets=\{\[([^\]]*)\]\}/);
        expect(arr, `${name} has no facets={[...]} array`).not.toBeNull();
        expect(arr?.[1]).toContain(facetConst);
      });

      it('does not parse the facet string itself', () => {
        expect(src).not.toContain("split(':')");
      });

      it('renders the ONE shared control, not a local input', () => {
        expect(src).toContain('<AmountFacet');
      });
    });
  });

  it('keeps every grid on the same decoder', () => {
    GRIDS.forEach(({ name, file }) => {
      const src = read(file);
      expect(src, `${name} must import the shared decoder`).toMatch(
        /decodeAmount/,
      );
    });
  });

  it('the decoder and the control live in ONE module', () => {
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
    expect(grid).toContain('PROB_NOTE');
    expect(grid).toMatch(/Won deals sit at 100%/);
  });

  it('the High Probability chip filters the SERVER, with open_only', () => {
    const page = read('pages/Opportunities.tsx');
    expect(page).toMatch(/f === 'high_prob'/);
    expect(page).toMatch(/prob_range: `gte:\$\{HIGH_PROB_MIN\}`/);
    expect(page).toMatch(/open_only: 'true'/);
  });
});


describe('closed-amount filter wiring', () => {
  const grid = read('components/opportunities/OpportunitiesGrid.tsx');

  it('declares its own facet key, separate from TCV and probability', () => {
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
    expect(block).not.toContain('format="percent"');
    expect(block).toContain('currencyMix={currencyMix}');
  });

  it('APPENDS its caveat instead of replacing the money footnote', () => {
    const start = grid.indexOf('const BOOKED_FACET =');
    const block = grid.slice(start, start + 1200);
    expect(block).toContain('noteExtra={BOOKED_NOTE}');
    expect(block).not.toMatch(/\snote=\{BOOKED_NOTE\}/);
  });

  it('warns that the filter narrows to won deals', () => {
    expect(grid).toContain('BOOKED_NOTE');
    expect(grid).toMatch(/Shows won deals only/);
    expect(grid).toMatch(/pursuit estimate/);
  });

  it('the control supports appending without a second currency sentence', () => {
    const facet = read('components/enterprise/AmountFacet.tsx');
    expect(facet).toContain('noteExtra');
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
