import { describe, expect, it } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

import type { BriefItem } from '@/lib/api/endpoints';
import { TooltipProvider } from '@/components/ui/tooltip';
import { NewsCard } from './NewsCard';

const item = (over: Partial<BriefItem>): BriefItem => ({
  id: 'i', headline: 'h', summary: 's', kind: 'contract', tone: 'good', material: true,
  source: { title: 'Release', url: 'https://x.test/r', quote: 'q', published_at: '2026-10-20' },
  source_count: 1, company_confirmed: false, found_at: '2026-10-20T10:00:00Z',
  subject_name: null, confirmation_label: null, ...over,
});

const wrap = (ui: React.ReactNode) => render(
  <QueryClientProvider client={new QueryClient()}><TooltipProvider>{ui}</TooltipProvider></QueryClientProvider>,
);

describe('NewsCard', () => {
  it('tags items new since last look and labels a one-source rumour', () => {
    wrap(
      <NewsCard
        kind="accounts"
        recordId="a1"
        newIds={new Set(['n1'])}
        news={{
          total: 2, new_ids: ['n1'], not_found: null,
          items: [
            item({ id: 'n1', headline: 'Preferred supplier for Harrow', tone: 'good', kind: 'contract' }),
            item({ id: 'r1', headline: 'Talks to sell the pallet network', kind: 'ownership', tone: 'watch', confirmation_label: 'one source, unconfirmed' }),
          ],
        }}
      />,
    );
    expect(screen.getByText(/2 items · 1 new since you last looked/)).toBeInTheDocument();
    const fresh = screen.getByText('Preferred supplier for Harrow').closest('li')!;
    expect(within(fresh).getByText('New')).toBeInTheDocument();
    expect(within(fresh).getByText('Good')).toBeInTheDocument();
    expect(within(fresh).getByText('Contract')).toBeInTheDocument();
    const rumour = screen.getByText('Talks to sell the pallet network').closest('li')!;
    expect(within(rumour).queryByText('New')).toBeNull();
    expect(within(rumour).getByText('one source, unconfirmed')).toBeInTheDocument();
    expect(within(rumour).getByText('Watch')).toBeInTheDocument();
    expect(within(rumour).getByText('Ownership')).toBeInTheDocument();
  });

  it('says what was looked for and not found when there is no news', () => {
    wrap(
      <NewsCard kind="accounts" recordId="a1" newIds={new Set()}
        news={{ total: 0, new_ids: [], items: [], not_found: 'Looked for, not found: news on ownership.' }} />,
    );
    expect(screen.getByText('Looked for, not found: news on ownership.')).toBeInTheDocument();
  });

  it('offers the next page from the server when there is more', () => {
    wrap(
      <NewsCard kind="accounts" recordId="a1" newIds={new Set()}
        news={{ total: 25, new_ids: [], items: [item({ id: 'x' })], not_found: null }} />,
    );
    expect(screen.getByRole('button', { name: /Show more/ })).toBeInTheDocument();
  });
});
