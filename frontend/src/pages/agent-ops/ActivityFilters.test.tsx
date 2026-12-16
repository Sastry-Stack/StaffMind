/**
 * ActivityFilters — the filter contract.
 *
 * Live checks cover geometry (control heights, chip wrapping) because jsdom has
 * no layout. What is tested here is behaviour: which filters are plural, that
 * "All" means no filter, that the cost column is one switch rather than half a
 * pair, and that the multi-select list keeps its search.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import fs from 'node:fs';
import path from 'node:path';

vi.mock('@/lib/api/endpoints', () => ({ Exports: { dataset: vi.fn() } }));

import { ActivityFilters, type ActivityFilterState } from './ActivityFilters';

const SRC = fs.readFileSync(path.resolve(__dirname, 'ActivityFilters.tsx'), 'utf8')
  .replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '');

const registry = [
  { agent_id: 'AGT-COACH', name: 'Deal Coach' },
  { agent_id: 'AGT-RC', name: 'Revenue Controller' },
  { agent_id: 'AGT-03', name: 'MQL Scoring' },
] as never[];

const base: ActivityFilterState = {
  showCost: false, statuses: [], agentIds: [], windowDays: 30, dateFrom: '', dateTo: '',
};

const draw = (over: Partial<ActivityFilterState> = {}, onChange = vi.fn()) => {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <ActivityFilters
          value={{ ...base, ...over }}
          onChange={onChange}
          registry={registry}
          total={23}
          isFiltered={false}
          exportParams={{}}
        />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return onChange;
};

beforeEach(() => vi.clearAllMocks());

describe('approval is a plural dropdown, and empty means no filter', () => {
  it('renders as a multi-select, not a strip of chips', () => {
    // Six chips in a row was the widest thing on the card and the reason the
    // row wrapped; both plural filters are dropdowns now.
    draw();
    expect(screen.getByTestId('status-multiselect')).toBeInTheDocument();
    expect(screen.queryByTestId('status-all')).toBeNull();
  });

  it('says "All approvals" when nothing is chosen', () => {
    draw();
    expect(screen.getByText('All approvals')).toBeInTheDocument();
  });

  it('shows what is chosen, by its label not its key', () => {
    draw({ statuses: ['pending'] });
    expect(screen.getByText('Needs review')).toBeInTheDocument();
  });

  it('lets its list be wider than its compact trigger', () => {
    // Otherwise long labels truncate in the list, where reading them is the
    // whole point of opening it.
    expect(SRC).toMatch(/contentClassName="min-w-\[14rem\]"/);
  });

  it('derives its options from HITL_META', () => {
    expect(SRC).toMatch(/label:\s*HITL_META\[k\]\.label/);
  });
});

describe('cost is ONE switch, not half of a pair', () => {
  it('has a single cost control and no Duration toggle', () => {
    draw();
    expect(screen.getByTestId('toggle-cost')).toBeInTheDocument();
    expect(screen.queryByTestId('measure-runs')).toBeNull();
    expect(screen.queryByTestId('measure-cost')).toBeNull();
  });

  it('reports the switch', () => {
    const onChange = draw({ showCost: false });
    fireEvent.click(screen.getByTestId('toggle-cost'));
    expect(onChange).toHaveBeenCalledWith({ showCost: true });
  });

  it('says which state it is in', () => {
    draw({ showCost: true });
    expect(screen.getByText('Shown')).toBeInTheDocument();
  });
});

describe('the agent filter is plural and searchable', () => {
  it('uses the shared MultiSelectField, not a native select or a single picker', () => {
    const { container } = render(
      <QueryClientProvider client={new QueryClient()}>
        <MemoryRouter>
          <ActivityFilters
            value={base} onChange={vi.fn()} registry={registry}
            total={0} isFiltered={false} exportParams={{}}
          />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    expect(container.querySelector('select')).toBeNull();
    expect(SRC).toContain("from '@/components/shared/MultiSelectField'");
    expect(SRC).not.toMatch(/<EntityPicker/);
  });

  it('says "All agents" when nothing is chosen — empty means no filter here', () => {
    // MultiSelectField is a FORM control where empty reads as "none selected";
    // as a FILTER the placeholder has to say what empty actually means.
    draw();
    expect(screen.getByText('All agents')).toBeInTheDocument();
  });

  it('shows what is chosen', () => {
    draw({ agentIds: ['AGT-COACH'] });
    expect(screen.getByText('Deal Coach')).toBeInTheDocument();
  });

  it('lets its list be wider than its compact trigger', () => {
    // At the trigger's width, "Shortfall-Against-Target Narrative" truncated
    // in the list.
    expect(SRC).toMatch(/contentClassName="min-w-\[20rem\]"/);
  });

  it('keeps the AGT code as a secondary line', () => {
    // Removing it was an over-correction: an AGT code is printed under every
    // Overview capability card, so it is established user-visible vocabulary —
    // unlike the dotted skill id, which appears nowhere.
    expect(SRC).toMatch(/hint: r\.agent_id/);
  });
});

describe('period stays single-select, so the slide still means something', () => {
  it('clears any custom range when a rolling window is picked', () => {
    // Otherwise the feed keeps honouring dates the control no longer shows.
    expect(SRC).toMatch(/windowDays: Number\(v\), dateFrom: '', dateTo: ''/);
  });

  it('offers Custom instead of a More dropdown', () => {
    draw();
    expect(screen.getByTestId('period-custom')).toBeInTheDocument();
    expect(SRC).not.toMatch(/More time ranges/);
  });

  it('reveals the shared themed date fields on Custom', () => {
    draw({ dateFrom: '2026-08-01' });
    expect(screen.getByTestId('activity-from')).toBeInTheDocument();
    expect(screen.getByTestId('activity-to')).toBeInTheDocument();
    expect(SRC).toContain("from '@/components/shared/DateField'");
  });
});

describe('the export says it is filtered', () => {
  it('marks the count when a filter is active', () => {
    const qc = new QueryClient();
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter>
          <ActivityFilters
            value={{ ...base, statuses: ['pending'] }} onChange={vi.fn()}
            registry={registry} total={7} isFiltered exportParams={{}}
          />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    expect(screen.getByText(/· filtered/)).toBeInTheDocument();
  });

  it('exports through the shared audited menu, never a hand-rolled download', () => {
    expect(SRC).toContain("from '@/components/shared/ExportMenu'");
  });
});
