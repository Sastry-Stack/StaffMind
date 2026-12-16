/**
 * Following is a company-research surface, so its sidebar link renders only
 * while the org has research switched on (and not while the settings load) —
 * the same `useResearchEnabled()` rule every research button follows. It sits
 * in the Ask StaffMind block, after Ask StaffMind, with no section heading of its own.
 */
import { readFileSync } from 'node:fs';
import { join } from 'node:path';

import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';

let researchOn = false;
vi.mock('@/lib/useOrgSettings', () => ({ useResearchEnabled: () => researchOn }));
vi.mock('../../contexts/AuthContext', () => ({
  useAuth: () => ({ user: { role: 'sales_rep', name: 'Dana Rep', email: 'dana@example.com' }, logout: vi.fn() }),
}));
vi.mock('./NotificationCenter', () => ({ NotificationCenter: () => null }));
vi.mock('./BookmarksMenu', () => ({ BookmarksMenu: () => null }));
vi.mock('../CommandPalette', () => ({ CommandPalette: () => null }));
vi.mock('./TourMenu', () => ({ TourButton: () => null }));

import { AppLayout } from './AppLayout';

const renderLayout = () => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <MemoryRouter initialEntries={['/today']}>
      <AppLayout><p>page</p></AppLayout>
    </MemoryRouter>
  </QueryClientProvider>,
);

describe('Following in the sidebar', () => {
  it('shows Following only when research is on', () => {
    researchOn = false;
    const { unmount } = renderLayout();
    expect(screen.getAllByRole('link', { name: /Ask StaffMind/ }).length).toBeGreaterThan(0);
    expect(screen.queryByRole('link', { name: /Following/ })).toBeNull();
    unmount();

    researchOn = true;
    renderLayout();
    const links = screen.getAllByRole('link', { name: /Following/ });
    expect(links[0]).toHaveAttribute('href', '/following');
  });

  it('sits after Ask StaffMind in the same block', () => {
    const src = readFileSync(join(__dirname, 'AppLayout.tsx'), 'utf-8');
    const staffmind = src.indexOf("path: '/ai-assistant'");
    const following = src.indexOf("path: '/following'");
    expect(staffmind).toBeGreaterThan(-1);
    expect(following).toBeGreaterThan(staffmind);
    // Same items array: no group boundary between the two entries.
    expect(src.slice(staffmind, following)).not.toMatch(/\],\s*\},\s*\{/);
  });
});
