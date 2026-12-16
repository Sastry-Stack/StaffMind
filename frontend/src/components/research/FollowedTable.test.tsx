import { describe, expect, it, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';

import type { FollowedRow } from '@/lib/api/endpoints';

const companies = vi.fn();
const unfollow = vi.fn();
const setFollowCompetitors = vi.fn();
vi.mock('@/lib/api/endpoints', async (orig) => {
  const real = await orig<typeof import('@/lib/api/endpoints')>();
  return {
    ...real,
    Research: {
      ...real.Research,
      companies: (p: unknown) => companies(p),
      unfollow: (id: string) => unfollow(id),
      setFollowCompetitors: (id: string, on: boolean) => setFollowCompetitors(id, on),
    },
  };
});
vi.mock('@/contexts/AuthContext', () => ({ useAuth: () => ({ user: { id: 'u1', role: 'sales_rep' } }) }));
vi.mock('sonner', () => ({ toast: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }) }));

import { FollowedTable } from './FollowedTable';

const row = (id: string, name: string, where: FollowedRow['in_staffmind'], extra: Partial<FollowedRow> = {}): FollowedRow => ({
  subject_id: id, name, in_staffmind: where, record_id: where === 'accounts' ? `r-${id}` : null,
  followed_through: ['Exa'], last_item_at: '2026-11-04', new_30d: 2, added_by: null, followed_at: null,
  follow_competitors: false, ...extra,
});

const renderTable = () => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <MemoryRouter><FollowedTable kind="company" /></MemoryRouter>
  </QueryClientProvider>,
);

const rowOf = (name: string) => screen.getByText(name).closest('tr') as HTMLElement;

describe('FollowedTable', () => {
  beforeEach(() => {
    companies.mockReset(); unfollow.mockReset(); setFollowCompetitors.mockReset();
    localStorage.clear();
  });

  it('unfollows only after the shared confirm dialog says so', async () => {
    companies.mockResolvedValue({
      rows: [row('s1', 'Brightwater Mutual', 'followed_only'), row('s2', 'Orinoco Foods', 'accounts')],
      total: 2, page: 1, page_size: 20,
    });
    unfollow.mockResolvedValue(undefined);
    renderTable();
    await screen.findByText('Brightwater Mutual');
    expect(screen.getByText('2 companies')).toBeInTheDocument();
    expect(within(rowOf('Orinoco Foods')).queryByRole('button', { name: 'Unfollow' })).toBeNull();
    expect(within(rowOf('Orinoco Foods')).getByRole('link', { name: 'Brief' }))
      .toHaveAttribute('href', '/brief/accounts/r-s2');

    fireEvent.click(within(rowOf('Brightwater Mutual')).getByRole('button', { name: 'Unfollow' }));
    const dialog = await screen.findByRole('dialog');
    expect(dialog).toHaveTextContent('Stop following Brightwater Mutual?');
    expect(unfollow).not.toHaveBeenCalled();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Unfollow' }));
    await waitFor(() => expect(unfollow).toHaveBeenCalledWith('s1'));
  });

  it('turns Also competitors on through the server', async () => {
    companies.mockResolvedValue({ rows: [row('s2', 'Orinoco Foods', 'accounts')], total: 1, page: 1, page_size: 20 });
    setFollowCompetitors.mockResolvedValue({});
    renderTable();
    fireEvent.click(await screen.findByRole('switch', { name: "Also follow Orinoco Foods's competitors" }));
    await waitFor(() => expect(setFollowCompetitors).toHaveBeenCalledWith('s2', true));
  });

  it('shows the spent column only when the server sends it', async () => {
    companies.mockResolvedValue({ rows: [row('s2', 'Orinoco Foods', 'accounts')], total: 1, page: 1, page_size: 20 });
    const { unmount } = renderTable();
    await screen.findByText('Orinoco Foods');
    expect(screen.queryByText('Spent, 30 days')).toBeNull();
    unmount();

    companies.mockResolvedValue({
      rows: [row('s2', 'Orinoco Foods', 'accounts', { spent_30d: '3.1' })], total: 1, page: 1, page_size: 20,
    });
    renderTable();
    expect(await screen.findByText('Spent, 30 days')).toBeInTheDocument();
    expect(await screen.findByText('$3.10')).toBeInTheDocument();
  });
});
