import { describe, expect, it, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';

import type { FollowingItem, FollowingWhere } from '@/lib/api/endpoints';

const feed = vi.fn();
vi.mock('@/lib/api/endpoints', async (orig) => {
  const real = await orig<typeof import('@/lib/api/endpoints')>();
  return { ...real, Research: { ...real.Research, feed: (p: unknown) => feed(p) } };
});
vi.mock('@/components/shared/AccountQuickCreateModal', () => ({
  AccountQuickCreateModal: ({ open, initialName }: { open: boolean; initialName?: string }) =>
    open ? <div role="dialog">New account: {initialName}</div> : null,
}));
vi.mock('@/components/shared/ContactQuickCreateModal', () => ({
  ContactQuickCreateModal: () => null,
}));

import { NewItemsFeed } from './NewItemsFeed';

const item = (
  id: string, name: string, kind: 'company' | 'person', where: FollowingWhere,
  extra: Partial<FollowingItem['subject']> = {},
): FollowingItem => ({
  id, headline: `${name} news`, summary: '', kind: 'operations', tone: 'good', material: false,
  source: { title: 'Release', url: 'https://example.com/r', quote: 'q', published_at: '2026-11-05' },
  source_count: 1, company_confirmed: true, found_at: '2026-11-05T08:00:00Z',
  subject_name: null, confirmation_label: null, service: 'exa',
  subject: {
    id: `s-${id}`, name, kind, in_staffmind: where, competitor_of: null,
    record_id: where === 'accounts' || where === 'leads' || where === 'contacts' ? `r-${id}` : null,
    ...extra,
  },
});

const rowOf = (headline: string) => screen.getByText(headline).closest('li') as HTMLElement;

describe('NewItemsFeed', () => {
  beforeEach(() => { feed.mockReset(); });

  it('offers Add as an account only for followed-only companies', async () => {
    feed.mockResolvedValue({
      items: [
        item('1', 'Brightwater Mutual', 'company', 'followed_only'),
        item('2', 'Orinoco Foods', 'company', 'accounts'),
        item('3', 'Caldera Freight', 'company', 'competitor', { competitor_of: 'Northwind Ops' }),
        item('4', 'Nadia Olsen', 'person', 'followed_only'),
      ],
      total: 4, page: 1, page_size: 20,
    });
    render(<MemoryRouter><NewItemsFeed /></MemoryRouter>);
    await screen.findByText('Brightwater Mutual news');

    const addButtons = screen.getAllByRole('button', { name: 'Add as an account' });
    expect(addButtons).toHaveLength(1);
    expect(within(rowOf('Brightwater Mutual news')).getByRole('button', { name: 'Add as an account' }))
      .toBeInTheDocument();

    expect(within(rowOf('Orinoco Foods news')).getByRole('link', { name: 'Open the brief' }))
      .toHaveAttribute('href', '/brief/accounts/r-2');
    expect(within(rowOf('Caldera Freight news')).getByText('Competitor of Northwind Ops')).toBeInTheDocument();
    expect(within(rowOf('Caldera Freight news')).queryByRole('button')).toBeNull();
    expect(within(rowOf('Nadia Olsen news')).getByRole('button', { name: 'Add as a contact' }))
      .toBeInTheDocument();

    fireEvent.click(addButtons[0]!);
    expect(await screen.findByRole('dialog')).toHaveTextContent('New account: Brightwater Mutual');
  });

  it('asks the server again for a chip, and a page at a time', async () => {
    feed.mockResolvedValue({ items: [item('1', 'Orinoco Foods', 'company', 'accounts')], total: 30, page: 1, page_size: 20 });
    render(<MemoryRouter><NewItemsFeed /></MemoryRouter>);
    await screen.findByText('Orinoco Foods news');
    expect(feed).toHaveBeenLastCalledWith({ filter: 'all', page: 1, page_size: 20 });
    fireEvent.click(screen.getByRole('button', { name: 'Watch only' }));
    await waitFor(() => expect(feed).toHaveBeenLastCalledWith({ filter: 'watch', page: 1, page_size: 20 }));
    feed.mockResolvedValue({ items: [item('9', 'Halvorsen Logistics', 'company', 'accounts')], total: 30, page: 2, page_size: 20 });
    fireEvent.click(await screen.findByRole('button', { name: /Show more/ }));
    await waitFor(() => expect(feed).toHaveBeenLastCalledWith({ filter: 'watch', page: 2, page_size: 20 }));
    expect(await screen.findByText('Halvorsen Logistics news')).toBeInTheDocument();
  });
});
