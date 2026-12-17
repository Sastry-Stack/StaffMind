import { describe, it, expect, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

const layout = vi.fn();
const saveLayout = vi.fn();
vi.mock('@/lib/api/endpoints', () => ({
  Today: { layout: () => layout(), saveLayout: (w: unknown) => saveLayout(w) },
  kpiRangeKey: (r: unknown) => JSON.stringify(r),
}));
vi.mock('@/components/today/widgets/registry', () => ({
  WIDGET_REGISTRY: {
    revenue_kpis: { render: () => <div>revenue tiles</div> },
    my_tasks: { render: () => <h3>My tasks</h3>, ownsHeader: true },
    lead_funnel: { render: () => <div>lead tiles</div> },
    day0_setup: {
      render: (ctx: { onHide: () => void }) => (
        <button onClick={ctx.onHide}>Dismiss setup</button>
      ),
      ownsHeader: true,
    },
  },
}));
vi.mock('@/components/today/CustomizeTodaySheet', () => ({ CustomizeTodaySheet: () => null }));
vi.mock('@/components/kpi/KpiPeriodSelect', () => ({ KpiPeriodSelect: () => null }));

import { TodayRail } from './TodayRail';

const renderRail = () => {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <TodayRail />
    </QueryClientProvider>,
  );
};

const WIDGETS = [
  { key: 'revenue_kpis', title: 'Revenue KPIs', description: 'Attainment, gap, coverage and weighted pipeline vs plan.', visible: true },
  { key: 'my_tasks', title: 'My tasks', description: 'Your next steps — overdue, due today, upcoming.', visible: true },
  { key: 'lead_funnel', title: 'Lead funnel', description: 'New leads this period and conversion rate.', visible: true },
];

beforeEach(() => {
  layout.mockReset();
  saveLayout.mockReset();
  saveLayout.mockResolvedValue({ widgets: WIDGETS, catalog: [] });
  layout.mockResolvedValue({ widgets: WIDGETS, catalog: [] });
});

describe('TodayRail', () => {
  it('heads every headerless widget with its catalog title + one-liner', async () => {
    renderRail();
    await waitFor(() => expect(screen.getByTestId('today-rail')).toBeInTheDocument());

    for (const key of ['Revenue KPIs', 'Lead funnel']) {
      const section = screen.getByRole('region', { name: key });
      expect(within(section).getByRole('heading', { name: key })).toBeInTheDocument();
    }
    expect(screen.getByText(/Attainment, gap, coverage/)).toBeInTheDocument();
    expect(screen.getByText(/New leads this period/)).toBeInTheDocument();
  });

  it('does NOT double up on a widget that already shows its own title', async () => {
    renderRail();
    await waitFor(() => expect(screen.getByTestId('today-rail')).toBeInTheDocument());

    const section = screen.getByRole('region', { name: 'My tasks' });
    expect(within(section).getAllByRole('heading', { name: 'My tasks' })).toHaveLength(1);
    expect(screen.queryByText(/Your next steps — overdue/)).toBeNull();
  });

  it('persists a widget that dismisses itself, so Customize can bring it back', async () => {
    const withDay0 = [...WIDGETS, { key: 'day0_setup', title: 'Setup checklist', description: 'Day-0 org configuration.', visible: true }];
    layout.mockResolvedValue({ widgets: withDay0, catalog: [] });
    renderRail();
    await waitFor(() => expect(screen.getByText('Dismiss setup')).toBeInTheDocument());

    fireEvent.click(screen.getByText('Dismiss setup'));
    await waitFor(() => expect(saveLayout).toHaveBeenCalledOnce());
    expect(saveLayout.mock.calls[0][0]).toContainEqual({ key: 'day0_setup', visible: false });
    expect(saveLayout.mock.calls[0][0]).toContainEqual({ key: 'my_tasks', visible: true });
  });

  it('names each block as a landmark, hidden widgets excluded', async () => {
    layout.mockResolvedValue({
      widgets: [...WIDGETS.slice(0, 2), { ...WIDGETS[2], visible: false }],
      catalog: [],
    });
    renderRail();
    await waitFor(() => expect(screen.getByTestId('today-rail')).toBeInTheDocument());

    expect(screen.getAllByRole('region').map((r) => r.getAttribute('aria-label')))
      .toEqual(['Revenue KPIs', 'My tasks']);
  });
});
