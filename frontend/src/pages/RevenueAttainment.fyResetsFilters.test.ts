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
    expect(SRC).toContain('onFiscalYearChange={handleFiscalYearChange}');
    expect(SRC).not.toContain('onFiscalYearChange={setFiscalYear}');
  });

  it('does it in the handler, not an effect on fiscalYear', () => {
    expect(SRC).not.toMatch(/useEffect\(\s*\(\)\s*=>\s*\{[^}]*setRegionId\(null\)/);
  });

  it('still rebuilds options only from an unfiltered payload', () => {
    expect(SRC).toContain('regionId === null ? state.data?.by_region : undefined');
    expect(SRC).toContain('offeringId === null ? state.data?.by_service_offering : undefined');
  });
});
