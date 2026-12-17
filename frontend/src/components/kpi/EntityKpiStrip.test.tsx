import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

vi.mock('@/lib/api/endpoints', () => ({
  EntityKpis: { opportunities: vi.fn(), leads: vi.fn() },
  kpiRangeKey: (r: { period: string; start?: string; end?: string }) =>
    `${r.period}:${r.start ?? ''}:${r.end ?? ''}`,
}));

import { EntityKpiStrip } from './EntityKpiStrip';
import { KpiTileGrid } from './KpiTileGrid';
import { EntityKpis } from '@/lib/api/endpoints';

const api = EntityKpis as unknown as {
  opportunities: ReturnType<typeof vi.fn>; leads: ReturnType<typeof vi.fn>;
};

const oppPayload = {
  entity: 'opportunities', period: 'quarter',
  tiles: [
    { key: 'open_opps', label: 'Open opportunities', unit: 'count', value: 9,
      currency: null, so_what: '9 open in your view', drill_to: '/opportunities' },
    { key: 'won_period', label: 'Won this quarter', unit: 'count', value: 3, currency: null,
      so_what: '3 won this quarter (0 prior period)', drill_to: '/opportunities',
      delta: { value: '+3', direction: 'up', positive: true } },
    { key: 'win_rate', label: 'Win rate this quarter', unit: 'percent', value: 75,
      currency: null, so_what: '3 won of 4 decided this quarter', drill_to: '/revenue-attainment' },
  ],
};

const renderStrip = (variant: 'rates' | 'full') => {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter><EntityKpiStrip entity="opportunities" variant={variant} showPeriodTabs={false} /></MemoryRouter>
    </QueryClientProvider>,
  );
};

beforeEach(() => { api.opportunities.mockReset(); api.leads.mockReset(); });

describe('EntityKpiStrip', () => {
  it('rates variant hides the funnel-shown open count, keeps rates + delta', async () => {
    api.opportunities.mockResolvedValue(oppPayload);
    renderStrip('rates');
    expect(await screen.findByText('Won this quarter')).toBeInTheDocument();
    expect(screen.getByText('Win rate this quarter')).toBeInTheDocument();
    expect(screen.getByText('+3')).toBeInTheDocument();
    expect(screen.queryByText('Open opportunities')).toBeNull();
  });

  it('full variant keeps the open count', async () => {
    api.opportunities.mockResolvedValue(oppPayload);
    renderStrip('full');
    expect(await screen.findByText('Open opportunities')).toBeInTheDocument();
    expect(screen.getByText('Won this quarter')).toBeInTheDocument();
  });

  it('self-hides when there are no tiles', async () => {
    api.opportunities.mockResolvedValue({ entity: 'opportunities', period: 'quarter', tiles: [] });
    const { container } = renderStrip('full');
    await waitFor(() => expect(api.opportunities).toHaveBeenCalled());
    expect(container.querySelector('[data-testid="entity-kpi-strip-opportunities"]')).toBeNull();
  });
});

describe('EntityKpiStrip — dense variant', () => {
  const TILES = [
    {
      key: 'new_period', label: 'New this quarter', unit: 'count', value: 7,
      currency: null, so_what: '7 new this quarter (0 prior period)',
      delta: { value: '+7', direction: 'up', positive: true }, drill_to: '/leads',
    },
    {
      key: 'conversion_rate', label: 'Conversion rate', unit: 'percent', value: 57,
      currency: null, so_what: '4 converted of 7 decided leads (all-time)',
      delta: null, drill_to: null,
    },
  ];

  const renderDense = () =>
    render(
      <MemoryRouter>
        <KpiTileGrid tiles={TILES as never} dense />
      </MemoryRouter>,
    );

  it('shows every value, and every label minus the period the selector states', () => {
    renderDense();
    expect(screen.getByText('New')).toBeInTheDocument();
    expect(screen.getByTitle('New this quarter')).toBeInTheDocument();
    expect(screen.getByText('7')).toBeInTheDocument();
    expect(screen.getByText('Conversion rate')).toBeInTheDocument();
    expect(screen.getByText('57%')).toBeInTheDocument();
  });

  it('keeps the delta chip', () => {
    renderDense();
    expect(screen.getByText('+7')).toBeInTheDocument();
  });

  it('keeps the so-what — truncated, never dropped', () => {
    renderDense();
    const sw = screen.getByText('7 new this quarter (0 prior period)');
    expect(sw).toBeInTheDocument();
    expect(sw).toHaveClass('truncate');
    expect(sw).toHaveAttribute('title', '7 new this quarter (0 prior period)');
  });

  it('keeps the drill-through only where the tile defines one', () => {
    renderDense();
    expect(screen.getByRole('button', { name: /new this quarter — open details/i })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /conversion rate — open details/i })).not.toBeInTheDocument();
  });

  it('renders no tall MetricCard value class in dense mode', () => {
    const { container } = renderDense();
    expect(container.querySelector('.text-xl')).toBeNull();
  });


  it('renders the value as the largest text on the tile', () => {
    const { container } = renderDense();
    const value = screen.getByText('7');
    expect(value.className).toMatch(/text-2xl/);
    expect(value.className).toMatch(/font-(semi)?bold/);
    expect(value.className).toMatch(/tabular-nums/);
    expect(container.querySelectorAll('.text-2xl')).toHaveLength(2);
  });

  it('carries the tone colour on the value', () => {
    renderDense();
    expect(screen.getByText('57%').className).toMatch(/text-primary/);
    expect(screen.getByText('7').className).toMatch(/text-muted-foreground/);
  });

  it('does not re-grow a card around the number', () => {
    const { container } = renderDense();
    expect(container.innerHTML).not.toContain('bg-primary/10');
    expect(container.querySelector('.border')).toBeNull();
  });

  it('caps tile width — never stretched half the page wide', () => {
    const { container } = renderDense();
    const row = container.querySelector('.flex.flex-wrap');
    expect(row).not.toBeNull();
    for (const wrapper of Array.from(row!.children)) {
      expect(wrapper.className).toContain('max-w-sm');
      expect(wrapper.className).not.toContain('basis-');
    }
  });


  it('does not let tiles stack on desktop', () => {
    const { container } = renderDense();
    const row = container.querySelector('.flex.flex-wrap');
    expect(row?.className).toContain('lg:flex-nowrap');
  });

  it('lets a tile shrink and truncate rather than forcing a row break', () => {
    const { container } = renderDense();
    const row = container.querySelector('.flex.flex-wrap');
    for (const wrapper of Array.from(row!.children)) {
      expect(wrapper.className).toContain('lg:flex-1');
      expect(wrapper.className).toContain('min-w-0');
      expect(wrapper.className).toContain('max-w-sm');
    }
  });

  it('makes a drillable tile fill its box, so tiles cannot misalign', () => {
    const { container } = renderDense();
    const btn = screen.getByRole('button', { name: /new this quarter — open details/i });
    expect(btn.className).toContain('w-full');
    expect(btn.className).toContain('h-full');
    const card = btn.firstElementChild!;
    expect(card.className).toContain('w-full');
    expect(card.className).toContain('h-full');
    const plain = container.querySelectorAll('.max-w-sm');
    expect(plain.length).toBeGreaterThan(0);
  });

  it('keeps the label subordinate to the value', () => {
    renderDense();
    const label = screen.getByText('Conversion rate');
    expect(label.className).toMatch(/text-\[11px\]/);
    expect(label.className).toMatch(/text-muted-foreground/);
  });
});

describe('EntityKpiStrip — dense strip is a single row', () => {
  const TILES = [
    { key: 'new_period', label: 'New this quarter', unit: 'count', value: 15,
      currency: null, so_what: '15 new this quarter (0 prior period)',
      delta: { value: '+15', direction: 'up', positive: true }, drill_to: null },
    { key: 'conversion_rate', label: 'Conversion rate', unit: 'percent', value: 75,
      currency: null, so_what: '9 converted of 12 decided leads (all-time)',
      delta: null, drill_to: null },
  ];

  const renderStrip = async (dense: boolean) => {
    api.leads.mockResolvedValue({ entity: 'leads', period: 'quarter', tiles: TILES });
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const utils = render(
      <QueryClientProvider client={qc}>
        <MemoryRouter>
          <EntityKpiStrip entity="leads" dense={dense} />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    await waitFor(() => expect(screen.getByText('Conversion rate')).toBeInTheDocument());
    return utils;
  };

  it('puts the period select in the SAME flex row as the tiles', async () => {
    await renderStrip(true);
    const row = screen.getByTestId('entity-kpi-strip-leads');
    expect(row.className).toContain('flex');
    const select = screen.getByRole('button', { name: /kpi period/i });
    expect(row).toContainElement(select);
    expect(row.className).not.toContain('space-y');
  });

  it('anchors the label + period control on the LEFT, before the tiles', async () => {
    await renderStrip(true);
    const row = screen.getByTestId('entity-kpi-strip-leads');
    const heading = screen.getByRole('heading', { name: /insights/i });
    const control = screen.getByRole('button', { name: /kpi period/i });
    const firstGroup = row.firstElementChild!;
    expect(firstGroup).toContainElement(heading);
    expect(firstGroup).toContainElement(control);
  });

  it('names the tiles honestly — no filtering claim, no section-title lie', async () => {
    await renderStrip(true);
    expect(screen.getByRole('heading', { name: 'Insights' })).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: /lead analytics/i })).not.toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: /filter/i })).not.toBeInTheDocument();
  });

  it('does NOT add the insights label to the stacked (non-dense) layout', async () => {
    await renderStrip(false);
    expect(screen.queryByRole('heading', { name: /insights/i })).not.toBeInTheDocument();
  });

  it('keeps the stacked layout (select on its own line) when NOT dense', async () => {
    await renderStrip(false);
    const wrap = screen.getByTestId('entity-kpi-strip-leads');
    expect(wrap.className).toContain('space-y');
  });
});
