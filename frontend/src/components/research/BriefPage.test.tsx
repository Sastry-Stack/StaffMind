import { describe, expect, it, vi, beforeEach, afterEach } from 'vitest';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes } from 'react-router-dom';

const brief = vi.fn();
const viewed = vi.fn();
const check = vi.fn();
const useThis = vi.fn();
vi.mock('@/lib/api/endpoints', async (orig) => ({
  ...(await orig<typeof import('@/lib/api/endpoints')>()),
  Research: {
    brief: (...a: unknown[]) => brief(...a),
    viewed: (...a: unknown[]) => viewed(...a),
    check: (...a: unknown[]) => check(...a),
    useThis: (...a: unknown[]) => useThis(...a),
    summary: vi.fn(),
    setCompetitors: vi.fn(),
    items: vi.fn(),
  },
}));

import type { BriefOut } from '@/lib/api/endpoints';
import Brief from '@/pages/Brief';

const out = (over: Partial<BriefOut> = {}): BriefOut => ({
  kind: 'accounts',
  record: { id: 'a1', name: 'Orinoco Foods', status: 'active_customer', owner: 'Daniel Okafor' },
  run: { id: 'run-2', status: 'done', trigger: 'added', finished_at: '2026-10-29T18:40:00Z', note: null },
  researched: {
    run_id: 'run-1', found_by: 'Researcher', via: ['Exa', 'Claude'], when: { trigger: 'added', at: '2026-10-29T18:40:00Z' },
    sources: 21, spend: null,
  },
  key_figures: [
    { field: 'staff', label: 'Staff', value: '4,812', value_number: 4812, currency: null, source: { title: 'Annual report', url: 'https://x.test/ar', quote: '4,812 people.', published_at: '2026-04-30' } },
  ],
  at_a_glance: [
    { key: 'whats_new', label: "What's new", value: 'Preferred supplier', source: null, likely: false, new: false, looked_for: null },
  ],
  about_company: {
    rows: [{
      field: 'staff', label: 'Staff', record_value: '4000', record_by: 'typed at intake', same: false, use_this: true,
      research: { id: 'f-1', field: 'staff', value: 'About 4,800', value_number: 4800, run_id: 'run-1',
        source: { title: 'Annual report', url: 'https://x.test/ar', quote: '4,812 people.', published_at: '2026-04-30' } },
    }],
    not_found: [],
  },
  people: { known: [], found: [] },
  competitors: { items: [], editable: true },
  news: { items: [], total: 0, new_ids: [], not_found: null },
  capped: null,
  services_missing: [],
  ...over,
});

const wrap = () => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <MemoryRouter initialEntries={['/brief/accounts/a1']}>
      <Routes><Route path="/brief/:kind/:id" element={<Brief />} /></Routes>
    </MemoryRouter>
  </QueryClientProvider>,
);

describe('Brief page', () => {
  beforeEach(() => { brief.mockReset(); viewed.mockReset(); check.mockReset(); useThis.mockReset(); viewed.mockResolvedValue(undefined); });
  afterEach(() => vi.useRealTimers());

  it('leads with the header, the researched line and the cards, and marks the brief viewed once', async () => {
    brief.mockResolvedValue(out());
    wrap();
    expect(await screen.findByRole('heading', { name: 'Brief: Orinoco Foods' })).toBeInTheDocument();
    for (const l of screen.getAllByRole('link', { name: 'Open the account' })) expect(l).toHaveAttribute('href', '/accounts?account_id=a1');
    expect(screen.getByRole('button', { name: 'Check again now' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Summary' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Print' })).toBeInTheDocument();
    expect(screen.getByText(/via Exa and Claude/)).toBeInTheDocument();
    // Key figures sit in the header, under the company's name.
    const figures = screen.getByTestId('key-figures');
    expect(figures.closest('header')).not.toBeNull();
    expect(within(figures).getByText('4,812')).toBeInTheDocument();
    // The researched line names the done run it describes, not the latest one (run-2).
    expect(document.querySelector('[data-run-id="run-1"]')).not.toBeNull();
    for (const h of ['At a glance', 'About the company', 'People we know there', 'Competitors', 'News']) {
      expect(screen.getByText(h)).toBeInTheDocument();
    }
    await waitFor(() => expect(viewed).toHaveBeenCalledTimes(1));
    expect(viewed).toHaveBeenCalledWith('accounts', 'a1');
  });

  it('refetches every 5 seconds while the run is queued or running, then stops', async () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] });
    brief.mockResolvedValueOnce(out({ run: { id: 'run-3', status: 'running', trigger: 'on_demand', finished_at: null, note: null } }));
    brief.mockResolvedValue(out());
    wrap();
    expect(await screen.findByText(/Checking now/)).toBeInTheDocument();
    expect(brief).toHaveBeenCalledTimes(1);
    await act(async () => { vi.advanceTimersByTime(5000); });
    await waitFor(() => expect(brief).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(screen.queryByText(/Checking now/)).toBeNull());
    await act(async () => { vi.advanceTimersByTime(15000); });
    expect(brief).toHaveBeenCalledTimes(2);
    expect(viewed).toHaveBeenCalledTimes(1);
  });

  it('says the check could not be completed when the run failed', async () => {
    brief.mockResolvedValue(out({ run: { id: 'r', status: 'failed', trigger: 'on_demand', finished_at: null, note: 'Exa did not answer.' } }));
    wrap();
    expect(await screen.findByText(/The last check could not be completed/)).toBeInTheDocument();
    expect(screen.getByText(/Exa did not answer\./)).toBeInTheDocument();
  });

  it('shows the cap note when capped', async () => {
    brief.mockResolvedValue(out({ capped: { scope: 'org', message: "This month's research budget is reached." } }));
    wrap();
    expect(await screen.findByText("This month's research budget is reached.")).toBeInTheDocument();
  });

  it('Check again now queues a run and Use this copies a value', async () => {
    brief.mockResolvedValue(out());
    check.mockResolvedValue({ run_id: 'run-9', status: 'queued' });
    useThis.mockResolvedValue({ field: 'staff', value: 'About 4,800', record: {} });
    wrap();
    fireEvent.click(await screen.findByRole('button', { name: 'Check again now' }));
    await waitFor(() => expect(check).toHaveBeenCalledWith('accounts', 'a1'));
    fireEvent.click(screen.getByRole('button', { name: /Use this/ }));
    await waitFor(() => expect(useThis).toHaveBeenCalledWith('accounts', 'a1', { fact_id: 'f-1' }));
  });
});
