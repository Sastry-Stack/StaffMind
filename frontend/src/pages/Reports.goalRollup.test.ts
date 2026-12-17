import { describe, expect, it } from 'vitest';

import { goalBarModel } from './Reports';

describe('goalBarModel — server attainment consumed verbatim (H-8)', () => {
  it('uses the server attainment_pct, never recomputing from won+provisional', () => {
    const m = goalBarModel({
      target_tcv: '1000',
      won_to_date: '100',
      provisional_won: '900',
      in_pipeline: '0',
      attainment_pct: 10,
    });
    expect(m.pct).toBe(10);
  });

  it('renders 0-width (not NaN/Infinity) when the server sends null (no target)', () => {
    const m = goalBarModel({
      target_tcv: null,
      won_to_date: '100',
      provisional_won: '0',
      in_pipeline: '0',
      attainment_pct: null,
    });
    expect(m.pct).toBe(0);
    expect(m.projectedPct).toBe(0);
  });

  it('projected bar = (won + provisional + pipeline)/target, capped at 100 — a visual affordance, not coverage', () => {
    const m = goalBarModel({
      target_tcv: '1000',
      won_to_date: '200',
      provisional_won: '100',
      in_pipeline: '900',
      attainment_pct: 20,
    });
    expect(m.projectedPct).toBe(100);
    expect(m.won).toBe(200);
    expect(m.provisional).toBe(100);
  });
});
