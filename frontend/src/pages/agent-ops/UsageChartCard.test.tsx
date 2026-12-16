/**
 * UsageChartCard — one metric, its own period, its own link out.
 *
 * recharts needs real layout, which jsdom has none of, so SVG geometry is
 * verified live in the browser. What is testable here is the contract: the card
 * owns its filter, an empty window reads as an absence rather than a blank
 * chart, the total keeps its explanation, and "More" navigates rather than
 * opening yet another range menu.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import fs from 'node:fs';
import path from 'node:path';

vi.mock('recharts', () => {
  const Wrap = ({ children }: { children?: React.ReactNode }) => (
    <div data-testid="chart-container">{children}</div>
  );
  const Chart = ({ children }: { children?: React.ReactNode }) => (
    <div data-testid="chart">{children}</div>
  );
  return {
    ResponsiveContainer: Wrap, BarChart: Chart, LineChart: Chart,
    Bar: () => null, Line: () => null, XAxis: () => null, YAxis: () => null,
    CartesianGrid: () => null, Tooltip: () => null,
  };
});
vi.mock('@/lib/api/endpoints', () => ({ Agents: { usageSeries: vi.fn() } }));

import { TooltipProvider } from '@/components/ui/tooltip';
import { UsageChartCard } from './UsageChartCard';
import { Agents } from '@/lib/api/endpoints';

const api = Agents as unknown as { usageSeries: ReturnType<typeof vi.fn> };

const SRC = fs.readFileSync(path.resolve(__dirname, 'UsageChartCard.tsx'), 'utf8')
  .replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '');

const series = (over: Record<string, unknown> = {}) => ({
  window_days: 30,
  bucket: 'day' as const,
  points: [
    { ts: '2026-08-10T00:00:00+00:00', runs: 16, cost_usd: '0.0900' },
    { ts: '2026-08-11T00:00:00+00:00', runs: 0, cost_usd: '0' },
  ],
  total_runs: 16,
  total_cost_usd: '0.0900',
  ...over,
});

// The card fetches through useRemoteData (React Query) and its InfoHint uses
// Radix Tooltip, so both providers are required. App.tsx supplies them in the
// real app; a bare render does not. Same setup as EditDealDrawer's tests.
const draw = (props: Partial<React.ComponentProps<typeof UsageChartCard>> = {}) => {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
    <MemoryRouter>
      <TooltipProvider>
        <UsageChartCard
          metric="runs"
          title="Runs"
          info={<span>how it is counted</span>}
          windowDays={30}
          onWindowChange={vi.fn()}
          moreHref="/agent-ops/activity?window=30"
          moreLabel="See all runs"
          {...props}
        />
      </TooltipProvider>
    </MemoryRouter>
    </QueryClientProvider>,
  );
};

beforeEach(() => {
  api.usageSeries.mockReset();
  api.usageSeries.mockResolvedValue(series());
});

describe('UsageChartCard — the card owns its period', () => {
  it('offers its own range buttons and reports a change', async () => {
    const onWindowChange = vi.fn();
    draw({ onWindowChange });
    fireEvent.click(screen.getByRole('button', { name: '7d' }));
    expect(onWindowChange).toHaveBeenCalledWith(7);
  });

  it('marks the active range', () => {
    draw({ windowDays: 15 });
    expect(screen.getByRole('button', { name: '15d' })).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByRole('button', { name: '30d' })).toHaveAttribute('aria-pressed', 'false');
  });

  it('fetches for ITS window, so two cards cannot share one period', async () => {
    draw({ windowDays: 7 });
    await waitFor(() => expect(api.usageSeries).toHaveBeenCalledWith(7));
  });
});

describe('UsageChartCard — "More" goes somewhere, it is not a range menu', () => {
  it('renders a link, not a dropdown', () => {
    draw();
    const link = screen.getByRole('link', { name: /See all runs/ });
    expect(link).toHaveAttribute('href', '/agent-ops/activity?window=30');
  });

  it('has no second control also called More', () => {
    // Two "More"s on one card is a coin toss for the reader, which is why the
    // range overflow dropdown was dropped from the card.
    expect(SRC).not.toMatch(/More time ranges/);
    expect(SRC).not.toMatch(/DropdownMenu/);
  });
});

describe('UsageChartCard — totals and their explanation', () => {
  it('shows the run total, and keeps an info hint on it', async () => {
    draw();
    expect(await screen.findByText('16')).toBeInTheDocument();
    // The KPI cards these replaced carried this explanation; it had to survive.
    expect(screen.getByLabelText('How is this calculated?')).toBeInTheDocument();
  });

  it('shows cost to three decimals', async () => {
    draw({ metric: 'cost', title: 'Model cost', moreLabel: 'See cost per run' });
    expect(await screen.findByText('$0.090')).toBeInTheDocument();
  });
});

describe('UsageChartCard — an empty window is an absence', () => {
  it('says nothing ran, and draws no chart', async () => {
    api.usageSeries.mockResolvedValue(series({ total_runs: 0, points: [] }));
    draw();
    expect(await screen.findByText(/No runs in the last 30 days/)).toBeInTheDocument();
    expect(screen.queryByTestId('chart')).toBeNull();
  });
});

describe('UsageChartCard — plotting contract', () => {
  it('gives the chart ONE y-axis — no dual axis', () => {
    expect(SRC).not.toMatch(/yAxisId=/);
    expect(SRC).not.toMatch(/orientation="right"/);
  });

  it('does not smooth the cost line', () => {
    expect(SRC).toMatch(/type="linear"/);
    expect(SRC).not.toMatch(/type="monotone"/);
  });

  it('never re-derives the bucket rule the server applied', () => {
    expect(SRC).not.toMatch(/window_days\s*<=?\s*\d/);
  });
});
