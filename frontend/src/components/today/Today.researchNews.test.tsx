/**
 * Today's news card: material news on the company of the viewer's own open
 * lead or deal. The Researcher is a real backend agent, so its pill is an
 * `agent` source, the card carries its research_item evidence ref (rule 3: no
 * AI-labelled element without a ref), and its one action opens the brief.
 */
import { describe, it, expect, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';

import type { TodayItem, TodayQueueResponse } from '@/lib/api/endpoints';
import { TooltipProvider } from '@/components/ui/tooltip';

const NEWS: TodayItem = vi.hoisted(() => ({
  fingerprint: 'research_news:i1',
  type: 'research_news',
  title: 'New on Northwind Ops: confirms talks to sell its pallet network',
  why_now: 'Ownership · today · found by Researcher',
  detail: 'The board confirmed it is in talks with two buyers.',
  evidence_refs: ['research_item:i1', 'https://northwind.example/news/1'],
  source_employee: 'researcher',
  action: { kind: 'open_brief', brief_kind: 'leads', record_id: 'lead-1' },
  subject: { type: 'research_subjects', id: 's1' },
  revenue_impact: 40000,
  urgency: 0.9,
  evidence_strength: 0.75,
  pinned: false,
  priority: { score: 0.5, components: { urgency: 0.9, revenue: 0.5, evidence: 0.75 }, why: 'news' },
}) as TodayItem);

vi.mock('@/lib/api/endpoints', async (importOriginal) => {
  const real = await importOriginal<typeof import('@/lib/api/endpoints')>();
  const queue: TodayQueueResponse = { as_of: '2026-11-05T09:00:00Z', primary: [NEWS], more: [], dismissed_count: 0 };
  return { ...real, Today: { ...real.Today, queue: () => Promise.resolve(queue) } };
});
vi.mock('@/components/staffmind/StaffMindDock', () => ({ StaffMindDock: () => null }));
vi.mock('@/components/today/TodayRail', () => ({ TodayRail: () => null }));
vi.mock('@/components/meetings/MeetingCaptureModal', () => ({ MeetingCaptureModal: () => null }));

import Today from '@/pages/Today';

const Where = () => <p data-testid="where">{useLocation().pathname}</p>;

describe('Today research news', () => {
  it('renders the Researcher pill as an agent source and opens the brief', async () => {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <TooltipProvider>
          <MemoryRouter initialEntries={['/today']}>
            <Routes>
              <Route path="/today" element={<Today />} />
              <Route path="*" element={<Where />} />
            </Routes>
          </MemoryRouter>
        </TooltipProvider>
      </QueryClientProvider>,
    );

    expect(await screen.findByText(NEWS.title)).toBeInTheDocument();
    expect(screen.getByText(NEWS.why_now)).toBeInTheDocument();
    // The provenance pill names the Researcher as a real backend agent.
    const pill = screen.getByText('Researcher');
    expect(pill.closest('span')).toHaveAttribute('title', 'Emitted by a real backend agent');
    // The evidence: the item itself and the page it came from.
    expect(screen.getByText('News item')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Source' })).toHaveAttribute('href', 'https://northwind.example/news/1');

    fireEvent.click(screen.getByRole('button', { name: /Open the brief/ }));
    await waitFor(() => expect(screen.getByTestId('where')).toHaveTextContent('/brief/leads/lead-1'));
  });
});
