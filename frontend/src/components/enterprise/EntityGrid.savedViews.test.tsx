/**
 * EntityGrid × saved views — the REGRESSION GUARD.
 *
 * `EntityGrid` is the single grid behind Opportunities, Leads, Accounts and
 * Contacts. Saved views were added inside it, which is the right place (one
 * implementation, rule 12) and also the risky place: a mistake there breaks four
 * pages at once.
 *
 * So the property this file exists to protect is the OPT-IN. A grid that passes
 * no `savedViewsEntity` must render, fetch and behave exactly as it did before —
 * no picker, no request, no altered state. That has to be a fact about the code,
 * not a promise in a commit message.
 *
 * The apply/read logic itself is verified live in the browser (it depends on
 * localStorage, debounce timing and real layout); what is asserted here is the
 * wiring and the source-level contract.
 */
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
          // NOTE: there is no `entity` prop — EntityGrid derives it from
          // queryKey[0] for its localStorage keys, which is why the picker's
          // default noun would read "test" here.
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
    // Not merely hidden — absent. A request would mean every grid in the product
    // pays for a feature only two of them use.
    draw();
    await waitFor(() => expect(fetchPage).toHaveBeenCalled());
    expect(api.list).not.toHaveBeenCalled();
  });

  it('still fetches its page exactly as before', async () => {
    draw();
    await waitFor(() => expect(fetchPage).toHaveBeenCalled());
    const arg = fetchPage.mock.calls[0][0] as Record<string, unknown>;
    // The saved-views work must not have added or renamed anything in the one
    // shape fetchPage and exportParams share.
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
    // With a default view present and deepLinked set, nothing may be applied.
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
    // savedViewsNoun explicitly: the default comes from queryKey[0], which is
    // 'test' in this harness and would make the assertion read oddly.
    draw({ savedViewsEntity: 'accounts', savedViewsNoun: 'accounts', deepLinked: true });
    await waitFor(() => expect(api.list).toHaveBeenCalled());
    expect(screen.getByTestId('saved-view-trigger')).toHaveTextContent('All accounts');
    // And the grid never queried with the view's keyword.
    const queries = fetchPage.mock.calls.map((c) => (c[0] as { q: string }).q);
    expect(queries.every((q) => q !== 'zzz')).toBe(true);
  });
});

describe('the apply/read contract (source level)', () => {
  it('saves the date PRESET, not only the resolved dates', () => {
    // Storing just from/to would freeze "Last 30 days" into whatever 30 days it
    // meant when saved — a rolling window that quietly stops rolling.
    expect(SRC).toMatch(/date_preset:\s*range\.preset/);
    expect(SRC).toMatch(/rangeForPreset\(preset\)/);
  });

  it('drops column keys the grid no longer has', () => {
    // A view saved before a column was removed must degrade to a working
    // layout, never a blank grid.
    expect(SRC).toMatch(/known\.has\(k\)/);
  });

  it('sets both the live and debounced keyword when applying', () => {
    // Otherwise the box shows the new keyword while the query still uses the old
    // one until the debounce catches up.
    expect(SRC).toMatch(/setDebouncedQ\(v\.q/);
  });

  it('reuses the existing resets for "All <noun>" instead of a third definition', () => {
    expect(SRC).toMatch(/clearToDefaults[\s\S]{0,200}clearAllFilters\(\)/);
    expect(SRC).toMatch(/clearToDefaults[\s\S]{0,200}resetColumns\(\)/);
  });

  it('saves an external facet that the Filters can express, and only those', () => {
    // Reported 2026-12-09: a reader clicked a salesperson's bar on the Forecast
    // roll-up, landed on that person's deals, and could not keep the list — Save
    // wrote a view WITHOUT the owner, so reopening it showed everybody. The
    // payload read `facets: { ...facetValues }`, and a drill facet never lives
    // there.
    const payload = SRC.slice(
      SRC.indexOf('currentViewPayload'), SRC.indexOf('applyViewPayload'),
    );
    // What is applied, narrowed to what a declared facet can show and clear.
    expect(payload).toMatch(/Object\.entries\(activeFacets\)/);
    expect(payload).toMatch(/facets \?\? \[\]\)\.some\(\(f\) => f\.key === k\)/);
    // NOT the raw grid state, which is the bug this replaced.
    expect(payload).not.toMatch(/facets: \{ \.\.\.facetValues \}/);
  });

  it('never writes the URL when applying a view', () => {
    // Drill-through params arrive as externalFacets and win by design; a view
    // that rewrote the URL would break that ordering and hijack real links.
    const applyBlock = SRC.slice(SRC.indexOf('applyViewPayload'), SRC.indexOf('clearToDefaults'));
    expect(applyBlock).not.toMatch(/setSearchParams|history\.|navigate\(/);
  });
});

describe('the column chooser stays usable (regressions found 2026-08-26)', () => {
  it('pins its placement and bounds its height to the viewport', () => {
    // On a short viewport Radix flipped it upward and the first rows ran off the
    // TOP of the screen, unreachable. Same defect, same fix as the shared
    // DateField calendar.
    // The literals moved into `popoverFit.ts` once a third popover hit the
    // same bug, so this now asserts the call site USES that one definition.
    // The values themselves are pinned in popoverFit.test.ts, and a sweep
    // there checks no popover in this folder skips them.
    const chooser = SRC.slice(SRC.indexOf('Choose columns'), SRC.indexOf('exportDataset &&'));
    expect(chooser).toMatch(/\{\.\.\.POPOVER_FIT\}/);
    expect(chooser).toMatch(/popoverMaxHeight\(\)/);
  });

  it('makes the whole row a label, not just the checkbox', () => {
    // The name was a bare <span>, so the only hit target was a 14px box while
    // the row showed `cursor-grab` — the row looked interactive and almost none
    // of it was. A <label> does this natively, with no click handler to
    // double-fire against the input.
    const chooser = SRC.slice(SRC.indexOf('Choose columns'), SRC.indexOf('exportDataset &&'));
    // The contract is the label SHAPE — the box AND the name in one hit target
    // that fills the row. The CURSOR moved out of this literal when the identity
    // column became reorderable and started sharing this row: it shows
    // `cursor-grab` (nothing to click, something to drag) while every other row
    // shows `cursor-pointer`, so the attribute is now an interpolation. Both are
    // asserted below, exclusively — a row must declare exactly one cursor.
    expect(chooser).toMatch(/<label className=\{`flex min-w-0 flex-1 items-center gap-2 /);
    expect(chooser).toMatch(/mandatory \? 'cursor-grab' : 'cursor-pointer'/);
    // And the list, not the shell, is what scrolls.
    expect(chooser).toMatch(/min-h-0 flex-1 space-y-0\.5 overflow-y-auto/);
  });
});
