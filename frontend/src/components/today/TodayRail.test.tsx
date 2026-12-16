/**
 * TodayRail — every block must say what it is.
 *
 * The rail stacked its widgets bare, and only two of them (My tasks, the Day-0
 * checklist) render their own title. So Revenue KPIs, the Opportunity funnel
 * and the Lead funnel arrived as three anonymous decks of tiles: you could see
 * the numbers but not which set of numbers you were reading. The rail now
 * supplies the heading from the server catalog for anything that lacks one —
 * and must NOT double up on the ones that don't.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

const layout = vi.fn();
const saveLayout = vi.fn();
vi.mock('@/lib/api/endpoints', () => ({
  Today: { layout: () => layout(), saveLayout: (w: unknown) => saveLayout(w) },
  kpiRangeKey: (r: unknown) => JSON.stringify(r),
}));
// The widgets themselves have their own suites; stub them so this is about the
// rail's section chrome. `my_tasks` keeps a title, mirroring the real panel.
vi.mock('@/components/today/widgets/registry', () => ({
  WIDGET_REGISTRY: {
    revenue_kpis: { render: () => <div>revenue tiles</div> },
    my_tasks: { render: () => <h3>My tasks</h3>, ownsHeader: true },
    lead_funnel: { render: () => <div>lead tiles</div> },
    // Mirrors the Day-0 card: renders its own header and can dismiss itself.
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

// useRemoteData rides react-query; give it a client that never retries so a
// test failure surfaces immediately instead of after three silent retries.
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
    // Exactly one "My tasks" heading — the panel's own.
    expect(within(section).getAllByRole('heading', { name: 'My tasks' })).toHaveLength(1);
    // ...and the rail did not print its description above the panel either.
    expect(screen.queryByText(/Your next steps — overdue/)).toBeNull();
  });

  it('persists a widget that dismisses itself, so Customize can bring it back', async () => {
    // The Day-0 card used to write its own localStorage flag: hidden forever,
    // and the Customize toggle — which looks like the switch — could not undo
    // it. Self-dismissal must go through the SAME layout the toggle edits.
    const withDay0 = [...WIDGETS, { key: 'day0_setup', title: 'Setup checklist', description: 'Day-0 org configuration.', visible: true }];
    layout.mockResolvedValue({ widgets: withDay0, catalog: [] });
    renderRail();
    await waitFor(() => expect(screen.getByText('Dismiss setup')).toBeInTheDocument());

    fireEvent.click(screen.getByText('Dismiss setup'));
    await waitFor(() => expect(saveLayout).toHaveBeenCalledOnce());
    expect(saveLayout.mock.calls[0][0]).toContainEqual({ key: 'day0_setup', visible: false });
    // Every other widget keeps its state — a dismissal is not a layout reset.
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
