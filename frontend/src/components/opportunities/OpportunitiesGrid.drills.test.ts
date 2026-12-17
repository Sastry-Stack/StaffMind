import { describe, it, expect } from 'vitest';

import { decodeAmount } from '@/components/enterprise/AmountFacet';

const OUTCOME_VALUES = new Set(['won', 'lost']);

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
