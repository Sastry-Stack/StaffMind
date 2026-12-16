/**
 * The shared "+ New account" modal can create a region without abandoning the
 * account.
 *
 * Reported 2026-08-25 from the lead create flow. This modal was the ONE region
 * picker in the product that offered no way to add a region — every other one
 * does (AccountEditDrawer, EditDealDrawer, OpportunityCreateWizard, the Accounts
 * page, and Leads twice). Because rule 12 makes this the single modal behind
 * every inline "+ New account", a rep who needed a region that did not exist yet
 * had to abandon the account they were half-way through, go to Settings, create
 * the region, and start again.
 *
 * The role gate is the part worth testing rather than the button. `canAddRegion`
 * mirrors REGION_CREATE_ROLES — CATALOG_CREATE_ROLES minus the region-scoped
 * roles — on the principle that whoever can USE a new region can create one. A
 * region-scoped role seeing this control would be offered something the server
 * refuses.
 */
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
// The dedup hook fires a debounced request while typing; it is not what this
// file is about.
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
  // jsdom ships neither of these and the picker's popover (cmdk) needs both.
  // Same local polyfill ApprovalDecisionDialog.test and MultiSelectField.test
  // already use.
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
    // The picker renders its add row inside the dropdown, so open it first.
    fireEvent.click(screen.getByText(/Pick a region|United States/));
    await waitFor(() =>
      expect(screen.getByText(/New region/i)).toBeInTheDocument(),
    );
  });

  it('withholds it from a region-scoped role', async () => {
    // pre_sales is region-scoped, so it may not create regions — offering the
    // control would promise something the server refuses.
    currentUser.role = 'pre_sales';
    open();
    fireEvent.click(screen.getByText(/Pick a region|United States/));
    await waitFor(() =>
      expect(screen.getByPlaceholderText(/Type to search/i)).toBeInTheDocument(),
    );
    expect(screen.queryByText(/New region/i)).toBeNull();
  });

  it('still requires a region before the account can be created', async () => {
    // The add affordance must not have loosened the existing requirement.
    open();
    const create = screen.getByRole('button', { name: /Create account/i });
    expect(create).toBeDisabled();
  });
});

describe('AccountQuickCreateModal — the wiring, from source', () => {
  // Rendering proves the button appears; these prove it is plumbed to the ONE
  // shared region modal and refreshes the list, which a render cannot show
  // without driving the nested dialog end to end.
  const SOURCE = require('node:fs').readFileSync(
    require('node:path').join(__dirname, 'AccountQuickCreateModal.tsx'), 'utf-8',
  ) as string;

  it('reuses the shared RegionQuickCreateModal rather than its own form', () => {
    expect(SOURCE).toContain('RegionQuickCreateModal');
    expect(SOURCE).not.toMatch(/Regions\.create/);
  });

  it('selects the new region and refreshes the list', () => {
    // Without the reloadKey bump the region exists but is not in the open
    // dropdown, so the user creates it and still cannot pick it.
    expect(SOURCE).toMatch(/setRegionReloadKey\(\(k\) => k \+ 1\); setRegionId\(r\.id\)/);
    expect(SOURCE).toContain('reloadKey={regionReloadKey}');
  });

  it('gates the control on canAddRegion', () => {
    expect(SOURCE).toMatch(/onAddNew=\{canAddRegion\(user\?\.role\)/);
  });

  it('closes the nested modal when this one reopens', () => {
    // Otherwise reopening "+ New account" can surface the region dialog from
    // the previous session on top of a fresh form.
    expect(SOURCE).toContain('setShowNewRegion(false); }');
  });
});
