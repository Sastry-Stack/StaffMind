import { describe, expect, it } from 'vitest';

import { describeActuals } from './actualsState';

/**
 * Ledger 4 (Actuals) is fed by Delivery/PMO. Until that integration lands the
 * ledger is empty, and the old KPI card rendered "$120,000 · 7.5% of plan"
 * from a single leftover build-test row — sitting two cards from
 * "95.6% attained", which reads as catastrophic under-delivery when it really
 * means "nobody is recording this yet". These tests pin the distinction
 * between NOT FED and GENUINELY ZERO, because they are different facts.
 */
describe('describeActuals', () => {
  it('reports "not connected" when nothing has ever been recorded', () => {
    const s = describeActuals({ total: 0, attainmentPct: null });
    expect(s.connected).toBe(false);
    expect(s.headline).toBe('Not connected');
    // The cardinal sin: never imply a measurement nobody is taking.
    expect(s.detail).toMatch(/Delivery\/PMO/);
    expect(s.showPercent).toBe(false);
  });

  it('does NOT show a percent of plan while the ledger is unfed', () => {
    // A target exists, so the backend can compute 0% — but 0% of plan is a
    // claim about delivery. Absence is not zero.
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
    // Actuals are append-only with signed corrections; a recognition fully
    // reversed nets to 0 but IS a fed ledger. Only never-recorded is "not
    // connected", which the caller signals with hasRows.
    const s = describeActuals({ total: 0, attainmentPct: 0, hasRows: true });
    expect(s.connected).toBe(true);
  });

  it('is defensive about missing input rather than inventing a number', () => {
    const s = describeActuals({});
    expect(s.connected).toBe(false);
    expect(s.showPercent).toBe(false);
  });
});
