import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';

const get = vi.fn();
vi.mock('@/lib/api/endpoints', async (orig) => ({
  ...(await orig<typeof import('@/lib/api/endpoints')>()),
  OrgSettings: { get: () => get(), patch: vi.fn(), schema: vi.fn() },
}));

import { BriefButton } from './BriefButton';

const wrap = (ui: React.ReactNode) => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <MemoryRouter>{ui}</MemoryRouter>
  </QueryClientProvider>,
);

describe('BriefButton', () => {
  beforeEach(() => { get.mockReset(); });

  it('renders nothing when research is off', async () => {
    get.mockResolvedValue({ research_enabled: false, research_available: false });
    const { container } = wrap(<BriefButton kind="accounts" id="a1" />);
    await waitFor(() => expect(get).toHaveBeenCalled());
    await new Promise((r) => setTimeout(r, 0));
    expect(container).toBeEmptyDOMElement();
  });

  it('renders nothing while the settings are loading', () => {
    get.mockReturnValue(new Promise(() => {}));
    const { container } = wrap(<BriefButton kind="accounts" id="a1" />);
    expect(container).toBeEmptyDOMElement();
  });

  it('links to the brief when research is on', async () => {
    get.mockResolvedValue({ research_enabled: true, research_available: true });
    wrap(<BriefButton kind="accounts" id="a1" />);
    const link = await screen.findByRole('link', { name: 'Brief' });
    expect(link).toHaveAttribute('href', '/brief/accounts/a1');
  });
});
