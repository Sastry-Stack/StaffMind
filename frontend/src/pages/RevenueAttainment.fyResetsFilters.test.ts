/**
 * Tombstone: changing the fiscal year clears the region and offering
 * narrowings.
 *
 * The bug: the option lists for both dropdowns are rebuilt ONLY from an
 * unfiltered payload (`regionId === null ? state.data?.by_region : undefined`).
 * A filter that survived a year change therefore kept the PREVIOUS year's
 * options on screen — offering a region that has no data in the year now being
 * viewed, which is precisely what deriving options from the payload was meant
 * to prevent.
 *
 * And the obvious alternative fix is a trap worth recording: clearing the
 * OPTION LISTS instead of the filters would leave the dropdown permanently
 * empty, because with a filter still active the payload never comes back
 * unfiltered, so the lists would have nothing to rebuild from.
 */
import { readFileSync } from 'node:fs';
import { join } from 'node:path';

import { describe, expect, it } from 'vitest';

const SRC = readFileSync(join(__dirname, 'RevenueAttainment.tsx'), 'utf8');

describe('changing the fiscal year', () => {
  it('clears BOTH narrowings, not just region', () => {
    const handler = /const handleFiscalYearChange = \([\s\S]*?\n  \};/.exec(SRC)?.[0] ?? '';
    expect(handler).toContain('setFiscalYear(fy)');
    expect(handler).toContain('setRegionId(null)');
    expect(handler).toContain('setOfferingId(null)');
  });

  it('is wired to the header, so the picker actually uses it', () => {
    // A handler defined and never passed would leave the bug in place while
    // looking fixed.
    expect(SRC).toContain('onFiscalYearChange={handleFiscalYearChange}');
    expect(SRC).not.toContain('onFiscalYearChange={setFiscalYear}');
  });

  it('does it in the handler, not an effect on fiscalYear', () => {
    // An effect would leave the query key at [newFY, oldRegion] for one render
    // and fire a fetch for a combination nobody asked for.
    expect(SRC).not.toMatch(/useEffect\(\s*\(\)\s*=>\s*\{[^}]*setRegionId\(null\)/);
  });

  it('still rebuilds options only from an unfiltered payload', () => {
    // The guard that makes the reset NECESSARY. If someone later drops it and
    // reads options from a filtered payload, the dropdown collapses to the one
    // row that payload contains.
    expect(SRC).toContain('regionId === null ? state.data?.by_region : undefined');
    expect(SRC).toContain('offeringId === null ? state.data?.by_service_offering : undefined');
  });
});
