/**
 * The Spend tab is leadership only: the page offers it to exactly the roles the
 * server lets read the ledger (RESEARCH_SPEND_ROLES mirrors MONEY_ROLES). A rep
 * sees the three feed/table tabs and never a tab that would only 403. With the
 * research switch off the page renders nothing to act on.
 */
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';

let role = 'sales_rep';
let researchOn = true;
vi.mock('@/contexts/AuthContext', () => ({ useAuth: () => ({ user: { role } }) }));
vi.mock('@/lib/api/endpoints', async (orig) => {
  const real = await orig<typeof import('@/lib/api/endpoints')>();
  const empty = () => Promise.resolve({ items: [], rows: [], total: 0, page: 1, page_size: 20 });
  return {
    ...real,
    Research: { ...real.Research, feed: empty, companies: empty, people: empty, spend: empty },
    OrgSettings: { ...real.OrgSettings, get: () => Promise.resolve({ research_enabled: researchOn, research_available: researchOn }) },
  };
});

import Following from '@/pages/Following';

const renderPage = () => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <MemoryRouter><Following /></MemoryRouter>
  </QueryClientProvider>,
);

describe('Following tabs', () => {
  it('shows three tabs to a rep and four to a sales manager', async () => {
    researchOn = true;
    role = 'sales_rep';
    const { unmount } = renderPage();
    expect((await screen.findAllByRole('tab')).map((t) => t.textContent)).toEqual(['New items', 'Companies', 'People']);
    unmount();

    role = 'sales_manager';
    renderPage();
    expect((await screen.findAllByRole('tab')).map((t) => t.textContent)).toEqual(['New items', 'Companies', 'People', 'Spend']);
  });

  it('never states how often anything is checked, nor promises research on a deal going active', async () => {
    researchOn = true;
    role = 'exec';
    const { container } = renderPage();
    fireEvent.mouseDown(await screen.findByRole('tab', { name: 'People' }), { button: 0 });
    expect(await screen.findByText(/public professional sources only/)).toBeInTheDocument();
    expect(container.textContent).not.toMatch(/every \d|hourly|daily|each night|on a schedule/i);
    expect(container.textContent).not.toMatch(/becomes active/i);
  });

  it('with research switched off renders no Follow box and no tabs, only that research is off', async () => {
    researchOn = false;
    role = 'org_admin';
    renderPage();
    expect(await screen.findByText('Company research is off for your organization.')).toBeInTheDocument();
    expect(screen.queryAllByRole('tab')).toHaveLength(0);
    expect(screen.queryByRole('textbox')).toBeNull();
  });
});
