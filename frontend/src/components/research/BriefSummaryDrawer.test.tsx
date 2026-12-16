import { createRef } from 'react';
import { describe, expect, it, vi, beforeEach } from 'vitest';
import { act, render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

const summary = vi.fn();
vi.mock('@/lib/api/endpoints', async (orig) => ({
  ...(await orig<typeof import('@/lib/api/endpoints')>()),
  Research: { summary: (...a: unknown[]) => summary(...a) },
}));

import type { AiInsightsDrawerHandle } from '@/components/enterprise';
import { BriefSummaryDrawer } from './BriefSummaryDrawer';

const wrap = (ui: React.ReactNode) => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{ui}</QueryClientProvider>,
);

describe('BriefSummaryDrawer', () => {
  beforeEach(() => { summary.mockReset(); });

  it('fetches nothing until opened, then shows the summary with its decision', async () => {
    summary.mockResolvedValue({ text: 'Orinoco is a supplier.', decision_id: 'd-1', prompt_version: 'v1' });
    const ref = createRef<AiInsightsDrawerHandle>();
    wrap(<BriefSummaryDrawer ref={ref} kind="accounts" recordId="a1" />);
    expect(summary).not.toHaveBeenCalled();
    act(() => ref.current!.open());
    expect(await screen.findByText('Orinoco is a supplier.')).toBeInTheDocument();
    expect(summary).toHaveBeenCalledWith('accounts', 'a1');
    expect(document.querySelector('[data-decision-id="d-1"]')).not.toBeNull();
    expect(screen.getByText(/written by Researcher/)).toBeInTheDocument();
  });

  it('labels the plain read as the brief\'s own lines, never as written by Researcher', async () => {
    summary.mockResolvedValue({ text: "What's new: Nothing yet.", decision_id: null, prompt_version: 'v1' });
    const ref = createRef<AiInsightsDrawerHandle>();
    wrap(<BriefSummaryDrawer ref={ref} kind="accounts" recordId="a1" />);
    act(() => ref.current!.open());
    expect(await screen.findByText(/Nothing yet/)).toBeInTheDocument();
    expect(screen.queryByText(/written by Researcher/)).toBeNull();
    expect(screen.getByText(/The brief's own lines/)).toBeInTheDocument();
  });
});
