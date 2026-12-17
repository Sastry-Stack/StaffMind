import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import fs from 'node:fs';
import path from 'node:path';

vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
vi.mock('@/contexts/AuthContext', () => ({
  useAuth: () => ({ user: { id: 'u1', role: 'sales_rep' } }),
}));
vi.mock('@/lib/api/endpoints', () => ({
  SavedViews: { list: vi.fn(), save: vi.fn(), update: vi.fn(), remove: vi.fn() },
  Exports: { dataset: vi.fn() },
}));

import { EntityGrid } from './EntityGrid';
import { SavedViews } from '@/lib/api/endpoints';

const api = SavedViews as unknown as Record<string, ReturnType<typeof vi.fn>>;

const SRC = fs.readFileSync(path.resolve(__dirname, 'EntityGrid.tsx'), 'utf8')
  .replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '');

type Row = { id: string; name: string };

const fetchPage = vi.fn(async () => ({
  rows: [{ id: '1', name: 'Acme' }] as Row[], total: 1,
}));

const draw = (props: Record<string, unknown> = {}) => {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <EntityGrid<Row>
          queryKey={['test', 'grid']}
          fetchPage={fetchPage}
          columns={[
            { key: 'name', header: 'Name', cell: (r) => r.name },
            { key: 'extra', header: 'Extra', cell: () => 'x' },
          ]}
          rowKey={(r) => r.id}
          defaultSort={{ key: 'created_at', order: 'desc' }}
          {...props}
        />
      </MemoryRouter>
    </QueryClientProvider>,
  );
};

beforeEach(() => {
  vi.clearAllMocks();
  api.list.mockResolvedValue({ items: [] });
  localStorage.clear();
});

describe('a grid that did NOT opt in is untouched', () => {
  it('renders no picker', async () => {
    draw();
    await waitFor(() => expect(fetchPage).toHaveBeenCalled());
    expect(screen.queryByTestId('saved-view-trigger')).toBeNull();
  });

  it('makes no saved-views request at all', async () => {
    draw();
    await waitFor(() => expect(fetchPage).toHaveBeenCalled());
    expect(api.list).not.toHaveBeenCalled();
  });

  it('still fetches its page exactly as before', async () => {
    draw();
    await waitFor(() => expect(fetchPage).toHaveBeenCalled());
    const arg = fetchPage.mock.calls[0][0] as Record<string, unknown>;
    expect(Object.keys(arg).sort()).toEqual(
      ['attentionActive', 'dateFrom', 'dateTo', 'facets', 'order', 'page', 'pageSize', 'q', 'sort'].sort(),
    );
    expect(arg.page).toBe(1);
  });

  it('renders its rows', async () => {
    draw();
    expect(await screen.findByText('Acme')).toBeInTheDocument();
  });
});

describe('a grid that opted in gets the picker', () => {
  it('renders it and asks for that grid\'s views', async () => {
    draw({ savedViewsEntity: 'accounts', savedViewsNoun: 'accounts' });
    await waitFor(() => expect(api.list).toHaveBeenCalledWith('accounts'));
    expect(screen.getByTestId('saved-view-trigger')).toBeInTheDocument();
  });

  it('passes the deep-link flag straight through', async () => {
    api.list.mockResolvedValue({
      items: [{
        id: 'v1', entity: 'accounts', name: 'Mine', is_default: true,
        payload: {
          q: 'zzz', sort: 'name', order: 'asc', date_preset: 'any',
          date_from: null, date_to: null, facets: {}, attention_active: false,
          hidden_columns: [], column_order: [],
        },
        created_at: null, updated_at: null,
      }],
    });
    draw({ savedViewsEntity: 'accounts', savedViewsNoun: 'accounts', deepLinked: true });
    await waitFor(() => expect(api.list).toHaveBeenCalled());
    expect(screen.getByTestId('saved-view-trigger')).toHaveTextContent('All accounts');
    const queries = fetchPage.mock.calls.map((c) => (c[0] as { q: string }).q);
    expect(queries.every((q) => q !== 'zzz')).toBe(true);
  });
});

describe('the apply/read contract (source level)', () => {
  it('saves the date PRESET, not only the resolved dates', () => {
    expect(SRC).toMatch(/date_preset:\s*range\.preset/);
    expect(SRC).toMatch(/rangeForPreset\(preset\)/);
  });

  it('drops column keys the grid no longer has', () => {
    expect(SRC).toMatch(/known\.has\(k\)/);
  });

  it('sets both the live and debounced keyword when applying', () => {
    expect(SRC).toMatch(/setDebouncedQ\(v\.q/);
  });

  it('reuses the existing resets for "All <noun>" instead of a third definition', () => {
    expect(SRC).toMatch(/clearToDefaults[\s\S]{0,200}clearAllFilters\(\)/);
    expect(SRC).toMatch(/clearToDefaults[\s\S]{0,200}resetColumns\(\)/);
  });

  it('saves an external facet that the Filters can express, and only those', () => {
    const payload = SRC.slice(
      SRC.indexOf('currentViewPayload'), SRC.indexOf('applyViewPayload'),
    );
    expect(payload).toMatch(/Object\.entries\(activeFacets\)/);
    expect(payload).toMatch(/facets \?\? \[\]\)\.some\(\(f\) => f\.key === k\)/);
    expect(payload).not.toMatch(/facets: \{ \.\.\.facetValues \}/);
  });

  it('never writes the URL when applying a view', () => {
    const applyBlock = SRC.slice(SRC.indexOf('applyViewPayload'), SRC.indexOf('clearToDefaults'));
    expect(applyBlock).not.toMatch(/setSearchParams|history\.|navigate\(/);
  });
});

describe('the column chooser stays usable (regressions found 2026-08-26)', () => {
  it('pins its placement and bounds its height to the viewport', () => {
    const chooser = SRC.slice(SRC.indexOf('Choose columns'), SRC.indexOf('exportDataset &&'));
    expect(chooser).toMatch(/\{\.\.\.POPOVER_FIT\}/);
    expect(chooser).toMatch(/popoverMaxHeight\(\)/);
  });

  it('makes the whole row a label, not just the checkbox', () => {
    const chooser = SRC.slice(SRC.indexOf('Choose columns'), SRC.indexOf('exportDataset &&'));
    expect(chooser).toMatch(/<label className=\{`flex min-w-0 flex-1 items-center gap-2 /);
    expect(chooser).toMatch(/mandatory \? 'cursor-grab' : 'cursor-pointer'/);
    expect(chooser).toMatch(/min-h-0 flex-1 space-y-0\.5 overflow-y-auto/);
  });
});
