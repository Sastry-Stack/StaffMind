import { describe, expect, it } from 'vitest';

import { describeActuals } from './actualsState';

describe('describeActuals', () => {
  it('reports "not connected" when nothing has ever been recorded', () => {
    const s = describeActuals({ total: 0, attainmentPct: null });
    expect(s.connected).toBe(false);
    expect(s.headline).toBe('Not connected');
    expect(s.detail).toMatch(/Delivery\/PMO/);
    expect(s.showPercent).toBe(false);
  });

  it('does NOT show a percent of plan while the ledger is unfed', () => {
    const s = describeActuals({ total: 0, attainmentPct: 0 });
    expect(s.connected).toBe(false);
    expect(s.showPercent).toBe(false);
  });

  it('shows the real figure once revenue is genuinely recognised', () => {
    const s = describeActuals({ total: 120000, attainmentPct: 7.5 });
    expect(s.connected).toBe(true);
    expect(s.showPercent).toBe(true);
    expect(s.headline).toBe('7.5% of plan recognised');
  });

  it('handles a fed ledger with no target set — figure, but no percentage', () => {
    const s = describeActuals({ total: 50000, attainmentPct: null });
    expect(s.connected).toBe(true);
    expect(s.showPercent).toBe(false);
    expect(s.headline).toBe('Recognised to date');
  });

  it('treats a net-zero ledger from signed corrections as connected', () => {
    const s = describeActuals({ total: 0, attainmentPct: 0, hasRows: true });
    expect(s.connected).toBe(true);
  });

  it('is defensive about missing input rather than inventing a number', () => {
    const s = describeActuals({});
    expect(s.connected).toBe(false);
    expect(s.showPercent).toBe(false);
  });
});
