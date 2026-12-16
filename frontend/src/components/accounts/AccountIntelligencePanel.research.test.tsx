/**
 * With company research on, the panel is the brief's snippet: what the company
 * does and its key figures, each sourced, with a link to the brief — read from
 * the glance, which never starts research. Neither the snippet nor Enrich shows
 * until the org's settings are read (no Enrich that turns into something else
 * under the cursor).
 */
import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';

const settings = vi.fn();
const glance = vi.fn();
const brief = vi.fn();
vi.mock('@/lib/api/endpoints', async (orig) => {
  const real = await orig<typeof import('@/lib/api/endpoints')>();
  return {
    ...real,
    OrgSettings: { get: () => settings(), patch: vi.fn(), schema: vi.fn() },
    Accounts: { intelligence: () => Promise.resolve(null) },
    Research: { ...real.Research, glance: (id: string) => glance(id), brief: (...a: unknown[]) => brief(...a) },
  };
});

import { AccountIntelligencePanel } from './AccountIntelligencePanel';

const wrap = () => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <MemoryRouter><AccountIntelligencePanel accountId="a1" onEnrich={vi.fn()} /></MemoryRouter>
  </QueryClientProvider>,
);

const source = { title: 'About Snowflake', url: 'https://snowflake.example/about', quote: 'The AI Data Cloud.', published_at: '2026-11-05', date_basis: 'read' as const };

describe('AccountIntelligencePanel with company research', () => {
  beforeEach(() => { settings.mockReset(); glance.mockReset(); brief.mockReset(); });

  it('shows what the company does and its key figures, and links to the brief', async () => {
    settings.mockResolvedValue({ research_enabled: true, research_available: true });
    glance.mockResolvedValue({
      researched: true,
      what_they_do: { value: 'A cloud data platform.', source },
      key_figures: [{ field: 'revenue', label: 'Revenue', value: 'Revenue was $4,683,946,000', value_number: 4683946000, currency: 'USD', source }],
    });
    wrap();
    const snippet = await screen.findByTestId('account-brief-snippet');
    expect(await within(snippet).findByText('A cloud data platform.')).toBeInTheDocument();
    expect(within(snippet).getByText('$4.68B')).toBeInTheDocument();
    expect(within(snippet).getByRole('link', { name: /Open the brief/ })).toHaveAttribute('href', '/brief/accounts/a1');
    expect(glance).toHaveBeenCalledWith('a1');
    expect(brief).not.toHaveBeenCalled(); // viewing an account never starts research
    expect(screen.queryByText(/Use this|lives in the Brief/)).toBeNull();
    expect(screen.queryByRole('button', { name: /Enrich/ })).toBeNull();
  });

  it('says plainly when nothing has been researched', async () => {
    settings.mockResolvedValue({ research_enabled: true, research_available: true });
    glance.mockResolvedValue({ researched: false, what_they_do: null, key_figures: [] });
    wrap();
    expect(await screen.findByText('Not researched yet.')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /Open the brief/ })).toBeInTheDocument();
  });

  it('keeps the enrichment flow when research is off', async () => {
    settings.mockResolvedValue({ research_enabled: false, research_available: false });
    wrap();
    expect(await screen.findByRole('button', { name: /Enrich with AI/ })).toBeInTheDocument();
    expect(screen.queryByTestId('account-brief-snippet')).toBeNull();
    expect(glance).not.toHaveBeenCalled();
  });

  it('shows neither the snippet nor Enrich while the settings load', async () => {
    settings.mockReturnValue(new Promise(() => {}));
    wrap();
    await waitFor(() => expect(screen.queryByText('Loading…')).toBeNull());
    expect(screen.queryByRole('button', { name: /Enrich/ })).toBeNull();
    expect(screen.queryByTestId('account-brief-snippet')).toBeNull();
  });
});
