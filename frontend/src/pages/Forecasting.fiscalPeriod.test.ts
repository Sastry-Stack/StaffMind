import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest';

import { currentFiscalPeriod } from './Forecasting';

// Pin "now" to 2026-07-16 (noon UTC → July in every timezone) so the fiscal
// quarter is deterministic regardless of the runner's clock/zone.
describe('currentFiscalPeriod — fiscal-aware default (QA #18)', () => {
  beforeAll(() => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date('2026-07-16T12:00:00Z'));
  });
  afterAll(() => vi.useRealTimers());

  it('calendar FY (start=Jan): July → FY2026 Q3', () => {
    expect(currentFiscalPeriod(1)).toEqual({ fy: 2026, q: 3 });
  });

  it('April FY (start=Apr): July is the 4th fiscal month → FY2026 Q2', () => {
    expect(currentFiscalPeriod(4)).toEqual({ fy: 2026, q: 2 });
  });

  it('July FY (start=Jul): July is fiscal month 1 → FY2026 Q1', () => {
    expect(currentFiscalPeriod(7)).toEqual({ fy: 2026, q: 1 });
  });

  it('October FY (start=Oct): July belongs to the FY that started Oct 2025 → FY2025 Q4', () => {
    expect(currentFiscalPeriod(10)).toEqual({ fy: 2025, q: 4 });
  });

  it('defaults to calendar FY when no start month is given', () => {
    expect(currentFiscalPeriod()).toEqual({ fy: 2026, q: 3 });
  });
});
