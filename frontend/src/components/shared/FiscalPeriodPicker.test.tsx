/**
 * §E (UI-UX-CONSISTENCY-REVIEW-2026-07-11) — one shared fiscal-year (+
 * optional quarter) picker replacing 2 near-duplicate hand-rolled versions
 * (Book of Business, Forecasting) and the total absence of one on Quota
 * Attainment / Regional Performance.
 *
 * REWRITTEN 2026-12-11. The years were a hardcoded 2019 anchor, measured
 * once against one migrated book. Two faults followed, and the old tests
 * pinned BOTH as correct:
 *
 *   1. It offered years with nothing in them — seven of them, for a book
 *      whose first closed deal is 2022. Same fault as a region filter that
 *      offers a region with no numbers.
 *   2. It offered FY 2019, which `fiscal_year: Query(ge=2020)` rejects in
 *      eight routers and schemas. That choice could only ever land on a red
 *      "Service unavailable" box.
 *
 * The range now comes from `GET /reports/fiscal-year-range`, derived from
 * the org's own targets, actuals and pipeline.
 */
import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

const rangeMock = vi.fn();

vi.mock('@/lib/api/endpoints', async (importOriginal) => {
  const actual = await importOriginal<Record<string, unknown>>();
  return { ...actual, Reports: { fiscalYearRange: () => rangeMock() } };
});

const { FiscalPeriodPicker } = await import('./FiscalPeriodPicker');

const range = (earliest: number, latest: number) => ({
  earliest_fiscal_year: earliest,
  latest_fiscal_year: latest,
  current_fiscal_year: new Date().getFullYear(),
  fiscal_year_start_month: 1,
  has_data: true,
  basis: 'revenue_data',
});

function renderPicker(ui: React.ReactElement) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: 0 } },
  });
  return render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>);
}

const optionTexts = () =>
  screen.getAllByRole('option').map((o) => o.textContent);

describe('FiscalPeriodPicker', () => {
  it('offers exactly the years the org has data for', async () => {
    // THE TOMBSTONE. Not a constant, not a rolling window — the server's
    // answer, used as given.
    rangeMock.mockResolvedValue(range(2024, 2027));
    const onFiscalYearChange = vi.fn();
    renderPicker(
      <FiscalPeriodPicker fiscalYear={2026} onFiscalYearChange={onFiscalYearChange} />,
    );

    await waitFor(() =>
      expect(optionTexts()).toEqual(['FY 2027', 'FY 2026', 'FY 2025', 'FY 2024']));

    const select = screen.getByLabelText(/fiscal year/i) as HTMLSelectElement;
    expect(select.value).toBe('2026');
    fireEvent.change(select, { target: { value: '2025' } });
    expect(onFiscalYearChange).toHaveBeenCalledWith(2025);
  });

  it('never offers a year below what the API accepts', async () => {
    // The reported 422: the picker offered FY 2019 and every revenue
    // endpoint refuses it. The server clamps, and the picker must not
    // widen the floor back out again.
    rangeMock.mockResolvedValue({ ...range(2020, 2027), basis: 'clamped_to_api_minimum' });
    renderPicker(<FiscalPeriodPicker fiscalYear={2026} onFiscalYearChange={vi.fn()} />);
    await waitFor(() => expect(optionTexts()).toContain('FY 2020'));
    expect(optionTexts()).not.toContain('FY 2019');
  });

  it('does NOT pad the list back out to last year', async () => {
    // This is the behaviour the old picker had and the old test pinned:
    // `Math.min(earliest, currentYear - 1)`. Correct for a constant floor,
    // wrong for a derived one — it re-adds an empty year, which is the
    // whole fault being fixed. Measured locally: the book starts FY 2026
    // and the min() was still offering FY 2025.
    const cfy = new Date().getFullYear();
    rangeMock.mockResolvedValue(range(cfy, cfy + 1));
    renderPicker(<FiscalPeriodPicker fiscalYear={cfy} onFiscalYearChange={vi.fn()} />);
    await waitFor(() => expect(optionTexts()).toEqual([`FY ${cfy + 1}`, `FY ${cfy}`]));
    expect(optionTexts()).not.toContain(`FY ${cfy - 1}`);
  });

  it('a caller can still ask for a narrower list', async () => {
    // An explicit prop is a deliberate decision and outranks the data.
    rangeMock.mockResolvedValue(range(2020, 2030));
    const cfy = new Date().getFullYear();
    renderPicker(
      <FiscalPeriodPicker
        fiscalYear={2026}
        onFiscalYearChange={vi.fn()}
        earliestYear={2024}
        yearsAfter={0}
      />,
    );
    await waitFor(() => expect(optionTexts()[0]).toBe(`FY ${cfy}`));
    expect(optionTexts()[optionTexts().length - 1]).toBe('FY 2024');
  });

  it('still renders a usable list when the range cannot be fetched', async () => {
    // An honest fallback, not an empty dropdown: a picker with no options
    // is a worse dead end than the one this replaced.
    rangeMock.mockRejectedValue(new Error('network'));
    const cfy = new Date().getFullYear();
    renderPicker(<FiscalPeriodPicker fiscalYear={cfy} onFiscalYearChange={vi.fn()} />);
    await waitFor(() => expect(optionTexts().length).toBeGreaterThan(0));
    expect(optionTexts()).toContain(`FY ${cfy}`);
    // Here — and only here — reaching last year is still worth guaranteeing,
    // because nothing is known about the data.
    expect(optionTexts()).toContain(`FY ${cfy - 1}`);
    expect(optionTexts()).not.toContain('FY 2019');
  });

  it('year-quarter mode renders the Annual/Q1-Q4 pill row and highlights the active one', async () => {
    rangeMock.mockResolvedValue(range(2025, 2027));
    const onQuarterChange = vi.fn();
    renderPicker(
      <FiscalPeriodPicker
        fiscalYear={2026}
        onFiscalYearChange={vi.fn()}
        quarter={2}
        onQuarterChange={onQuarterChange}
      />,
    );

    const q2 = await screen.findByRole('button', { name: /^Q2$/ });
    expect(q2).toHaveClass('bg-primary');

    fireEvent.click(screen.getByRole('button', { name: /^Q3$/ }));
    expect(onQuarterChange).toHaveBeenCalledWith(3);

    fireEvent.click(screen.getByRole('button', { name: /^FY$/ }));
    expect(onQuarterChange).toHaveBeenCalledWith(0);
  });

  it('year-only mode renders no quarter row', async () => {
    rangeMock.mockResolvedValue(range(2025, 2027));
    renderPicker(<FiscalPeriodPicker fiscalYear={2026} onFiscalYearChange={vi.fn()} />);
    await waitFor(() => expect(optionTexts().length).toBeGreaterThan(0));
    expect(screen.queryByRole('button', { name: /^Q1$/ })).not.toBeInTheDocument();
  });
});
