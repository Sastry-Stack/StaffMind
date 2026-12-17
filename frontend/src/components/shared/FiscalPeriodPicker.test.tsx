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
    rangeMock.mockResolvedValue({ ...range(2020, 2027), basis: 'clamped_to_api_minimum' });
    renderPicker(<FiscalPeriodPicker fiscalYear={2026} onFiscalYearChange={vi.fn()} />);
    await waitFor(() => expect(optionTexts()).toContain('FY 2020'));
    expect(optionTexts()).not.toContain('FY 2019');
  });

  it('does NOT pad the list back out to last year', async () => {
    const cfy = new Date().getFullYear();
    rangeMock.mockResolvedValue(range(cfy, cfy + 1));
    renderPicker(<FiscalPeriodPicker fiscalYear={cfy} onFiscalYearChange={vi.fn()} />);
    await waitFor(() => expect(optionTexts()).toEqual([`FY ${cfy + 1}`, `FY ${cfy}`]));
    expect(optionTexts()).not.toContain(`FY ${cfy - 1}`);
  });

  it('a caller can still ask for a narrower list', async () => {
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
    rangeMock.mockRejectedValue(new Error('network'));
    const cfy = new Date().getFullYear();
    renderPicker(<FiscalPeriodPicker fiscalYear={cfy} onFiscalYearChange={vi.fn()} />);
    await waitFor(() => expect(optionTexts().length).toBeGreaterThan(0));
    expect(optionTexts()).toContain(`FY ${cfy}`);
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
