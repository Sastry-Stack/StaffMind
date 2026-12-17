import { describe, it, expect, vi, beforeEach } from 'vitest';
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

const waitFor: typeof rtlWaitFor = (cb, opts) =>
  rtlWaitFor(cb, { timeout: 4000, ...opts });

vi.setConfig({ testTimeout: 20000 });

type Row = { id: string; name: string };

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

const clickWhenReady = async (label: string, byRole = false) => {
  await screen.findByText('Acme');
  const el = byRole
    ? screen.getByRole('button', { name: new RegExp(`^${label}$`, 'i') })
    : screen.getByLabelText(label);
  fireEvent.click(el);
};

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
    draw();
    await clickWhenReady('Next page');
    await waitFor(() => expect(lastCall().page).toBe(2));

    await clickWhenReady('Next page');
    await waitFor(() => expect(lastCall().page).toBe(3));
  });
});
