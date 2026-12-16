/**
 * Tombstone for the Forecast region filter (Hema's UAT enhancement).
 *
 * Pure checks against the page source, in the spirit of the sibling
 * `Forecasting.fiscalPeriod.test.ts`: the things that go wrong here are
 * SILENT, so they are worth pinning even though they are structural.
 *
 * The three silent failures this guards:
 *
 *  1. Omitting `regionId` from the react-query key. The page would serve the
 *     previous region's numbers from cache with no network call at all —
 *     no error, no spinner, just wrong figures under a new label.
 *  2. Forgetting that the AI Shortfall Brief cannot follow the filter. AGT-14
 *     runs org-wide and its stored decision has no region dimension, so
 *     generated PROSE would describe the whole company beneath a
 *     region-narrowed headline.
 *  3. Re-introducing the hardcoded Jan-Dec period, which is simply wrong for
 *     any org whose fiscal year does not start in January.
 */
import { readFileSync } from 'node:fs';
import { join } from 'node:path';

import { describe, expect, it } from 'vitest';

const SRC = readFileSync(join(__dirname, 'Forecasting.tsx'), 'utf8');

describe('Forecast region filter — the cache key', () => {
  it('includes the region, so a change actually refetches', () => {
    // Without this the page shows the previous region with no request made.
    expect(SRC).toMatch(/\['forecast',\s*'quarterly',\s*selFy,\s*selQ,\s*regionId/);
  });

  it('passes the region to BOTH the annual and the quarterly branch', () => {
    // The page has two fetch paths; narrowing only one would make the filter
    // work in some period modes and silently not in others.
    expect(SRC).toContain('bobCockpit(selFy, regionId || undefined)');
    expect(SRC).toMatch(/Forecast\.quarterly\(\s*selFy,\s*selQ,\s*regionId \|\| undefined/);
  });
});

describe('Forecast region filter — the control', () => {
  it('offers the unassigned bucket, not just catalogue regions', () => {
    // On the production book the region-less bucket is the majority of deals,
    // so omitting it would hide more than every real region combined. It is
    // not in the regions catalogue because it is the ABSENCE of a region.
    expect(SRC).toContain("id: 'unassigned', name: 'Global (Unassigned)'");
  });

  it('sources options from the catalogue, not the payload', () => {
    // The quarterly payload has no region axis, so the cockpit's
    // payload-derived options would leave all four quarter views empty.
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
    // This one CAN follow cheaply, so it does — a deal from another region
    // named under a region-scoped heading would be the same defect class.
    expect(SRC).toContain('...(regionId ? { region_id: regionId } : {})');
    // ...and it refetches when the region changes.
    expect(SRC).toContain('}, [regionId]);');
  });

  it('carries the region into the metric-card drill-throughs', () => {
    // Via the shared builder, never a hand-rolled query string.
    expect(SRC).toContain('opportunitiesHref({ open: true, regionId: regionId || null })');
  });
});

describe('Forecast — the fiscal period is the server\'s', () => {
  it('uses the returned window, not a hardcoded calendar year', () => {
    expect(SRC).toContain('bob.period_start ?? `${selFy}-01-01`');
    expect(SRC).toContain('bob.period_end ?? `${selFy}-12-31`');
    // The bare hardcoded form must not come back: it renders in the header
    // date range and is wrong for every non-January fiscal year (rule 5).
    expect(SRC).not.toMatch(/period_start: `\$\{selFy\}-01-01`,/);
  });
});

describe('Forecast — the roll-up chart shows ONE measure', () => {
  /**
   * This block used to assert that Target and Provisional had different fills,
   * because they had shared one and the legend showed two identical orange
   * squares. That fix was right for the chart as it then was, and the chart is
   * gone (2026-12-09): it stacked Won + Provisional + Pipeline with Target
   * beside them, so on an org that plans at COMPANY level — where every
   * person's Won, Provisional and Target are 0 — it drew a single blue bar
   * beneath a four-colour legend describing three series it never contained.
   *
   * The replacement is a strictly stronger invariant: one measure, one fill,
   * no legend. Two series cannot collide if there is only ever one.
   */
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
    // keepPrevious holds the PREVIOUS region's figures on screen while the new
    // ones load. Shipping it without an indicator would put one region's
    // numbers under another region's label with nothing admitting it.
    expect(SRC).toContain('keepPrevious: true');
    expect(SRC).toContain('aria-busy={state.refreshing}');
    expect(SRC).toMatch(/state\.refreshing[\s\S]{0,80}opacity-60/);
  });
});
