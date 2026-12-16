/**
 * KPI drill-through params must reach the API.
 *
 * Found live 2026-07-29 by clicking "Gap to Target" on Revenue Attainment: the
 * landing list showed 18 opportunities INCLUDING a Closed Won deal, while a
 * banner above claimed a filter was applied. The captured request was
 * `/opportunities?sort=close_date&order=asc&page=1&page_size=25` — the drill
 * params never left the browser.
 *
 * `toApiParams` built its payload from a fixed whitelist. `open_only` was
 * DERIVED from an open-stage selection and never read from the incoming facets,
 * and the four date-window params were not read at all. So three existing KPI
 * tiles — open opportunities, won-this-period, closing-this-period — all landed
 * unfiltered, even though their comments describe fixing exactly that
 * over-counting.
 *
 * These tests model the same transform, so a future whitelist edit that drops a
 * drill param fails here rather than silently showing the wrong deals.
 *
 * The mirror below is kept in step by hand, which is its weakness -- a mirror
 * can only ever test the mirror. The amount filter is therefore ALSO pinned
 * against the real source in `enterprise/amountFacetWiring.test.ts`, which is
 * what actually fails if a grid stops translating its facet. The one part not
 * mirrored here is `decodeAmount`: it is imported, because a second copy of the
 * decoder is exactly the drift this file is supposed to catch.
 */
import { describe, it, expect } from 'vitest';

import { decodeAmount } from '@/components/enterprise/AmountFacet';

const OUTCOME_VALUES = new Set(['won', 'lost']);

/** Mirrors OpportunitiesGrid.toApiParams. */
const toApiParams = (
  { q, sort, order, facets }: {
    q?: string; sort?: string; order?: string; facets: Record<string, string>;
  },
  accountId?: string,
) => {
  const stageVals = (facets.stage || '').split(',').filter(Boolean);
  const openStages = stageVals.filter((v) => !OUTCOME_VALUES.has(v));
  const outcomes = stageVals.filter((v) => OUTCOME_VALUES.has(v));
  return {
    q: q || undefined,
    account_id: accountId || undefined,
    stage: openStages.length ? openStages.join(',') : undefined,
    open_only: openStages.length || facets.open_only ? true : undefined,
    close_outcome: outcomes.length ? outcomes.join(',') : undefined,
    close_date_from: facets.close_date_from || undefined,
    close_date_to: facets.close_date_to || undefined,
    outcome_from: facets.outcome_from || undefined,
    outcome_to: facets.outcome_to || undefined,
    tcv_min: decodeAmount(facets.tcv_range).min,
    tcv_max: decodeAmount(facets.tcv_range).max,
    sort, order,
  };
};

describe('OpportunitiesGrid — drill-through params reach the API', () => {
  it('forwards open_only when a drill asks for it, with no stage selected', () => {
    // The Gap-to-Target case: without this the list included decided deals.
    const p = toApiParams({ facets: { open_only: 'true' } });
    expect(p.open_only).toBe(true);
    expect(p.stage).toBeUndefined();
  });

  it('still derives open_only from an open-stage selection', () => {
    const p = toApiParams({ facets: { stage: 'closing' } });
    expect(p.open_only).toBe(true);
    expect(p.stage).toBe('closing');
  });

  it('does NOT set open_only for an outcome-only selection', () => {
    // A won deal is closed by definition; open_only would return nothing.
    const p = toApiParams({ facets: { stage: 'won' } });
    expect(p.open_only).toBeUndefined();
    expect(p.close_outcome).toBe('won');
  });

  it('forwards the close-date window (the "closing this period" tile)', () => {
    const p = toApiParams({
      facets: { open_only: 'true', close_date_from: '2026-07-01', close_date_to: '2026-10-01' },
    });
    expect(p.close_date_from).toBe('2026-07-01');
    expect(p.close_date_to).toBe('2026-10-01');
    expect(p.open_only).toBe(true);
  });

  it('forwards the outcome window (the "won this period" tile)', () => {
    const p = toApiParams({
      facets: { stage: 'won', outcome_from: '2026-01-01', outcome_to: '2027-01-01' },
    });
    expect(p.outcome_from).toBe('2026-01-01');
    expect(p.outcome_to).toBe('2027-01-01');
    expect(p.close_outcome).toBe('won');
  });

  it('sends nothing extra when no drill is active', () => {
    const p = toApiParams({ facets: {} });
    for (const k of ['open_only', 'close_date_from', 'close_date_to', 'outcome_from', 'outcome_to']) {
      expect(p[k as keyof typeof p]).toBeUndefined();
    }
  });
});
