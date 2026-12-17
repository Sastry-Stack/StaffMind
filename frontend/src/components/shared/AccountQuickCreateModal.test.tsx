import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';

const currentUser: { role?: string } = { role: 'sales_ops' };

vi.mock('sonner', () => ({ toast: { error: vi.fn(), success: vi.fn(), info: vi.fn() } }));
vi.mock('@/contexts/AuthContext', () => ({ useAuth: () => ({ user: currentUser }) }));
vi.mock('@/lib/api/endpoints', () => ({
  Accounts: { create: vi.fn(), list: vi.fn().mockResolvedValue([]), dedupe: vi.fn() },
  Regions: { list: vi.fn().mockResolvedValue([
    { id: 'r-us', code: 'US', name: 'United States', default_currency: 'USD', is_active: true },
  ]), create: vi.fn() },
  Contacts: { list: vi.fn() },
  Leads: { list: vi.fn() },
  Opportunities: { list: vi.fn() },
  Offerings: { list: vi.fn() },
  Users: { directory: vi.fn() },
  LeadSources: { list: vi.fn() },
}));
vi.mock('@/components/shared/AccountDedupWarning', () => ({
  AccountDedupWarning: () => null,
  useAccountDedup: () => [],
}));

import { AccountQuickCreateModal } from './AccountQuickCreateModal';

const open = () =>
  render(
    <AccountQuickCreateModal open onClose={() => {}} onCreated={() => {}} />,
  );

beforeEach(() => {
  currentUser.role = 'sales_ops';
  Element.prototype.scrollIntoView = () => {};
  if (!('PointerEvent' in window)) {
    (window as unknown as { PointerEvent: unknown }).PointerEvent = MouseEvent;
  }
  if (!('ResizeObserver' in window)) {
    (window as unknown as { ResizeObserver: unknown }).ResizeObserver = class {
      observe() {}
      unobserve() {}
      disconnect() {}
    };
  }
});

describe('AccountQuickCreateModal — inline region create', () => {
  it('offers "+ New region" to a role that may create one', async () => {
    open();
    fireEvent.click(screen.getByText(/Pick a region|United States/));
    await waitFor(() =>
      expect(screen.getByText(/New region/i)).toBeInTheDocument(),
    );
  });

  it('withholds it from a region-scoped role', async () => {
    currentUser.role = 'pre_sales';
    open();
    fireEvent.click(screen.getByText(/Pick a region|United States/));
    await waitFor(() =>
      expect(screen.getByPlaceholderText(/Type to search/i)).toBeInTheDocument(),
    );
    expect(screen.queryByText(/New region/i)).toBeNull();
  });

  it('still requires a region before the account can be created', async () => {
    open();
    const create = screen.getByRole('button', { name: /Create account/i });
    expect(create).toBeDisabled();
  });
});

describe('AccountQuickCreateModal — the wiring, from source', () => {
  const SOURCE = require('node:fs').readFileSync(
    require('node:path').join(__dirname, 'AccountQuickCreateModal.tsx'), 'utf-8',
  ) as string;

  it('reuses the shared RegionQuickCreateModal rather than its own form', () => {
    expect(SOURCE).toContain('RegionQuickCreateModal');
    expect(SOURCE).not.toMatch(/Regions\.create/);
  });

  it('selects the new region and refreshes the list', () => {
    expect(SOURCE).toMatch(/setRegionReloadKey\(\(k\) => k \+ 1\); setRegionId\(r\.id\)/);
    expect(SOURCE).toContain('reloadKey={regionReloadKey}');
  });

  it('gates the control on canAddRegion', () => {
    expect(SOURCE).toMatch(/onAddNew=\{canAddRegion\(user\?\.role\)/);
  });

  it('closes the nested modal when this one reopens', () => {
    expect(SOURCE).toContain('setShowNewRegion(false); }');
  });
});
