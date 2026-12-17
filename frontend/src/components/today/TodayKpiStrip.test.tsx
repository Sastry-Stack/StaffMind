import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

vi.mock('@/lib/api/endpoints', () => ({
  Today: { kpis: vi.fn() },
  kpiRangeKey: (r: { period: string; start?: string; end?: string }) =>
    `${r.period}:${r.start ?? ''}:${r.end ?? ''}`,
}));

import { TodayKpiStrip } from './TodayKpiStrip';
import { Today } from '@/lib/api/endpoints';

const api = Today as unknown as { kpis: ReturnType<typeof vi.fn> };

const leadershipTiles = (period: string) => ({
  period, scope: 'org',
  tiles: [
    { key: 'attainment', label: 'Attainment', unit: 'percent', value: 25, currency: null,
      so_what: '25% attained, 50% of the period elapsed (behind pace)', drill_to: '/revenue-attainment' },
    { key: 'weighted_pipeline', label: 'Weighted pipeline', unit: 'currency', value: 1200000,
      currency: 'USD', so_what: 'USD 1,200,000 open (now)', drill_to: '/revenue-attainment' },
  ],
});

const renderStrip = () => {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter><TodayKpiStrip /></MemoryRouter>
    </QueryClientProvider>,
  );
};

beforeEach(() => api.kpis.mockReset());

describe('TodayKpiStrip', () => {
  it('renders tiles with value + so-what', async () => {
    api.kpis.mockResolvedValue(leadershipTiles('quarter'));
    renderStrip();
    expect(await screen.findByText('Attainment')).toBeInTheDocument();
    expect(screen.getByText('25%')).toBeInTheDocument();
    expect(screen.getByText(/behind pace/)).toBeInTheDocument();
    expect(screen.getByText('$1.2M')).toBeInTheDocument();
  });

  it('switches period via the slim popover and refetches', async () => {
    api.kpis.mockResolvedValue(leadershipTiles('quarter'));
    renderStrip();
    await screen.findByText('Attainment');
    expect(api.kpis).toHaveBeenCalledWith({ period: 'quarter' });
    fireEvent.click(screen.getByLabelText('KPI period'));
    fireEvent.click(await screen.findByText('Year'));
    await waitFor(() => expect(api.kpis).toHaveBeenCalledWith({ period: 'year' }));
  });

  it('self-hides when the role has no tiles', async () => {
    api.kpis.mockResolvedValue({ period: 'quarter', scope: 'none', tiles: [] });
    const { container } = renderStrip();
    await waitFor(() => expect(api.kpis).toHaveBeenCalled());
    expect(container.querySelector('[data-testid="today-kpi-strip"]')).toBeNull();
  });
});
