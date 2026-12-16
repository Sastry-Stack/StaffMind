import { describe, expect, it } from 'vitest';

import { goalBarModel } from './Reports';

// Leadership-math audit #5 (2026-07-21): GoalRollupPanel recomputed
// attainment client-side as (won + provisional)/target — ignoring the
// server-computed attainment_pct (Formula Library, FIRM wins only, H-8)
// that the payload already carries. The panel's secondary bar was also
// named "coverage" though it is NOT the canonical §I coverage metric.
// goalBarModel is the extracted pure view-model that pins the fix.
describe('goalBarModel — server attainment consumed verbatim (H-8)', () => {
  it('uses the server attainment_pct, never recomputing from won+provisional', () => {
    // provisional dwarfs firm won: a client-side (won+provisional)/target
    // recomputation would say 100%; the server (firm-only) says 10%.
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
    expect(m.projectedPct).toBe(100); // 1200/1000 capped
    expect(m.won).toBe(200);
    expect(m.provisional).toBe(100);
  });
});
