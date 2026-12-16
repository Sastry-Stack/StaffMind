/**
 * Re-sorting returns to page 1.
 *
 * Found while wiring the Account column's A-Z / Z-A sort (UAT 2026-09-16).
 * Sorting was the ONE control on this toolbar that did not reset the page —
 * facets, the search box, the date range, the attention chip and even column
 * reorder all did. On a single-page grid that is invisible, which is why it
 * survived; on a real list it is the difference between the feature working and
 * appearing not to:
 *
 *   a user on page 3 clicks "Account" to get A-Z, and lands on page 3 of the
 *   newly sorted list — so the rows they asked to see are precisely the ones
 *   not on screen, and the sort reads as broken.
 *
 * Behavioural rather than source-level: what matters is the ARGUMENT the grid
 * fetches with, and a source assertion on `setPage(1)` would keep passing if
 * the call were moved somewhere it no longer ran.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
// fireEvent, not user-event: this repo does not depend on
// @testing-library/user-event, and a test is not a reason to add a
// dependency (the convention MultiSelectField.test.tsx already records).
import { render, screen, waitFor as rtlWaitFor, fireEvent } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';

vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
vi.mock('@/contexts/AuthContext', () => ({
  useAuth: () => ({ user: { id: 'u1', role: 'sales_rep' } }),
}));
vi.mock('@/lib/api/endpoints', () => ({
  SavedViews: { list: vi.fn(), save: vi.fn(), update: vi.fn(), remove: vi.fn() },
  Exports: { dataset: vi.fn() },
}));

import { EntityGrid } from './EntityGrid';

/** The grid refetches through react-query on every interaction, so each step
 *  waits on real async work. The 1s default is enough in isolation and not
 *  always enough when the full suite runs in parallel — which showed up as this
 *  file failing only in a full run and passing alone. A longer ceiling costs
 *  nothing when the assertion passes immediately. */
const waitFor: typeof rtlWaitFor = (cb, opts) =>
  rtlWaitFor(cb, { timeout: 4000, ...opts });

// ...and the TEST budget has to exceed the sum of those waits, or a slow run
// dies on vitest's 5s default before any single waitFor has given up. Each test
// here drives three or four real refetches in sequence.
vi.setConfig({ testTimeout: 20000 });

type Row = { id: string; name: string };

// A total well past one page, so the pager actually renders.
const fetchPage = vi.fn(async () => ({
  rows: [{ id: '1', name: 'Acme' }] as Row[], total: 300,
}));

const lastCall = () =>
  fetchPage.mock.calls[fetchPage.mock.calls.length - 1][0] as Record<string, unknown>;

const draw = () => {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <EntityGrid<Row>
          queryKey={['test', 'grid']}
          fetchPage={fetchPage}
          columns={[
            { key: 'name', header: 'Name', sortKey: 'name', cell: (r) => r.name },
            { key: 'account', header: 'Account', sortKey: 'account', cell: () => 'x' },
          ]}
          rowKey={(r) => r.id}
          defaultSort={{ key: 'created', order: 'desc' }}
        />
      </MemoryRouter>
    </QueryClientProvider>,
  );
};

beforeEach(() => {
  vi.clearAllMocks();
  localStorage.clear();
});

/** Click a control once the TABLE is on screen. The headers and the pager
 *  mount with a resolved page and come and go around each refetch, so every
 *  interaction has to wait for the table rather than for the fetch. */
const clickWhenReady = async (label: string, byRole = false) => {
  await screen.findByText('Acme');
  const el = byRole
    ? screen.getByRole('button', { name: new RegExp(`^${label}$`, 'i') })
    : screen.getByLabelText(label);
  fireEvent.click(el);
};

/** The page the fetch FOR THIS SORT started at.
 *
 *  Deliberately not "wait until some call has page 1": the search-debounce
 *  effect fires ~300ms after mount and calls `setPage(1)` unconditionally, so a
 *  patient `waitFor` eventually sees a page-1 call no matter what sorting did.
 *  An assertion written that way passes against a build with the reset removed
 *  — verified by removing it. This pins the call the CLICK caused. */
const pageForSort = (sort: string, order: string): number | undefined =>
  (fetchPage.mock.calls.map((c) => c[0]) as Record<string, unknown>[])
    .find((a) => a.sort === sort && a.order === order)?.page as number | undefined;

describe('sorting and pagination', () => {
  it('sends the reader back to page 1 when the sort changes', async () => {
    draw();
    await clickWhenReady('Next page');
    await waitFor(() => expect(lastCall().page).toBe(2));

    await clickWhenReady('Account', true);
    await waitFor(() => expect(pageForSort('account', 'asc')).toBeDefined());
    expect(pageForSort('account', 'asc')).toBe(1);
  });

  it('also resets when only the DIRECTION flips', async () => {
    // The second click on the same header. Z-A is as much a re-sort as A-Z,
    // and it moves an entirely different set of rows to the front.
    draw();
    await clickWhenReady('Account', true);
    await waitFor(() => expect(pageForSort('account', 'asc')).toBeDefined());

    await clickWhenReady('Next page');
    await waitFor(() => expect(lastCall().page).toBe(2));

    await clickWhenReady('Account', true);
    await waitFor(() => expect(pageForSort('account', 'desc')).toBeDefined());
    expect(pageForSort('account', 'desc')).toBe(1);
  });

  it('leaves the page alone when the sort did not change', async () => {
    // Paging itself must still work. A reset on every fetch would pin the grid
    // to page 1 and make the pager useless — the opposite defect.
    draw();
    await clickWhenReady('Next page');
    await waitFor(() => expect(lastCall().page).toBe(2));

    await clickWhenReady('Next page');
    await waitFor(() => expect(lastCall().page).toBe(3));
  });
});
