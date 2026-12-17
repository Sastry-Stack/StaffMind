import { readFileSync } from 'node:fs';
import { join } from 'node:path';

import { describe, expect, it } from 'vitest';

const SRC = readFileSync(join(__dirname, 'Forecasting.tsx'), 'utf8');

describe('Forecast region filter — the cache key', () => {
  it('includes the region, so a change actually refetches', () => {
    expect(SRC).toMatch(/\['forecast',\s*'quarterly',\s*selFy,\s*selQ,\s*regionId/);
  });

  it('passes the region to BOTH the annual and the quarterly branch', () => {
    expect(SRC).toContain('bobCockpit(selFy, regionId || undefined)');
    expect(SRC).toMatch(/Forecast\.quarterly\(\s*selFy,\s*selQ,\s*regionId \|\| undefined/);
  });
});

describe('Forecast region filter — the control', () => {
  it('offers the unassigned bucket, not just catalogue regions', () => {
    expect(SRC).toContain("id: 'unassigned', name: 'Global (Unassigned)'");
  });

  it('sources options from the catalogue, not the payload', () => {
    expect(SRC).toContain('Regions.list()');
  });

  it('clears to no filter rather than to a magic value', () => {
    expect(SRC).toMatch(/onRegionChange\(e\.target\.value === 'all' \? '' : e\.target\.value\)/);
  });
});

describe('Forecast region filter — what cannot follow it says so', () => {
  it('flags the AI Shortfall Brief as org-wide when a region is selected', () => {
    expect(SRC).toContain('regionNarrowed={!!regionId}');
    expect(SRC).toMatch(/Covers the whole organisation/);
  });

  it('makes Top opportunity follow the region rather than mislabel it', () => {
    expect(SRC).toContain('...(regionId ? { region_id: regionId } : {})');
    expect(SRC).toContain('}, [regionId]);');
  });

  it('carries the region into the metric-card drill-throughs', () => {
    expect(SRC).toContain('opportunitiesHref({ open: true, regionId: regionId || null })');
  });
});

describe('Forecast — the fiscal period is the server\'s', () => {
  it('uses the returned window, not a hardcoded calendar year', () => {
    expect(SRC).toContain('bob.period_start ?? `${selFy}-01-01`');
    expect(SRC).toContain('bob.period_end ?? `${selFy}-12-31`');
    expect(SRC).not.toMatch(/period_start: `\$\{selFy\}-01-01`,/);
  });
});

describe('Forecast — the roll-up chart shows ONE measure', () => {
  it('draws exactly one Bar', () => {
    expect(SRC.match(/<Bar[\s]/g) ?? []).toHaveLength(1);
  });

  it('has no legend to mislabel — the heading names the measure instead', () => {
    expect(SRC).not.toContain('<Legend');
    expect(SRC).toContain('by ${lenses.find');
  });

  it('never re-adds the stacked series', () => {
    for (const dead of ['dataKey="provisional"', 'dataKey="target"', 'stackId']) {
      expect(SRC).not.toContain(dead);
    }
  });

  it('labels each bar with its value rather than leaving it to the axis', () => {
    expect(SRC).toContain('<LabelList');
  });
});

describe('Forecast — the stale window is never silent', () => {
  it('pairs keepPrevious with a visible dim', () => {
    expect(SRC).toContain('keepPrevious: true');
    expect(SRC).toContain('aria-busy={state.refreshing}');
    expect(SRC).toMatch(/state\.refreshing[\s\S]{0,80}opacity-60/);
  });
});
