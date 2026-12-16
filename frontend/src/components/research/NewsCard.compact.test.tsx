/**
 * The compact NewsCard on a record's page: nothing (and no read) while
 * research is off; otherwise the first few items from the server and the way
 * into the brief for the rest.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';

import type { BriefItem } from '@/lib/api/endpoints';

const settings = vi.fn();
const items = vi.fn();
vi.mock('@/lib/api/endpoints', async (orig) => {
  const real = await orig<typeof import('@/lib/api/endpoints')>();
  return {
    ...real,
    OrgSettings: { get: () => settings(), patch: vi.fn(), schema: vi.fn() },
    Research: { ...real.Research, items: (p: unknown) => items(p) },
  };
});

import { COMPACT_NEWS_PAGE_SIZE, NewsCard } from './NewsCard';

const item = (over: Partial<BriefItem>): BriefItem => ({
  id: 'i', headline: 'h', summary: 's', kind: 'contract', tone: 'good', material: true,
  source: { title: 'Release', url: 'https://x.test/r', quote: 'q', published_at: '2026-10-20' },
  source_count: 1, company_confirmed: false, found_at: '2026-10-20T10:00:00Z',
  subject_name: null, confirmation_label: null, ...over,
});

const wrap = (ui: React.ReactNode) => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <MemoryRouter>{ui}</MemoryRouter>
  </QueryClientProvider>,
);

describe('NewsCard compact', () => {
  beforeEach(() => { settings.mockReset(); items.mockReset(); });

  it('renders nothing and reads nothing while research is off', async () => {
    settings.mockResolvedValue({ research_enabled: false, research_available: false });
    const { container } = wrap(<NewsCard compact kind="leads" recordId="l1" />);
    await waitFor(() => expect(settings).toHaveBeenCalled());
    await new Promise((r) => setTimeout(r, 0));
    expect(container).toBeEmptyDOMElement();
    expect(items).not.toHaveBeenCalled();
  });

  it('shows the first page from the server and sends the rest to the brief', async () => {
    settings.mockResolvedValue({ research_enabled: true, research_available: true });
    items.mockResolvedValue({
      items: [item({ id: 'a', headline: 'Preferred supplier for Harrow' })],
      total: 7, page: 1, page_size: COMPACT_NEWS_PAGE_SIZE,
    });
    wrap(<NewsCard compact kind="leads" recordId="l1" />);

    expect(await screen.findByText('Preferred supplier for Harrow')).toBeInTheDocument();
    expect(items).toHaveBeenCalledWith({ lead_id: 'l1', page: 1, page_size: COMPACT_NEWS_PAGE_SIZE });
    expect(screen.getByText('7 items')).toBeInTheDocument();
    expect(screen.getByText('6 more in the brief.')).toBeInTheDocument();
    expect(screen.queryByText('New')).toBeNull();
    expect(screen.getByRole('link', { name: 'Open the brief' })).toHaveAttribute('href', '/brief/leads/l1');
  });
});
