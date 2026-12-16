/**
 * The Edit/Create User dialog picks a REGION, not a UUID.
 *
 * Found live (2026-07-28): the admin dialog rendered a raw
 * "Region ID (UUID) *" text box pre-filled with a bare UUID, and told the
 * admin to "copy from another user to place this user elsewhere". Three
 * problems, in rising order of seriousness:
 *
 *   1. it showed `87da8127-23fc-…` where every other form in the product
 *      shows a region NAME — unverifiable by eye;
 *   2. it was a parallel implementation of the shared `RegionPicker`
 *      (rule 12), which already backs the Account, Deal and Opportunity
 *      forms and reads the regions table via GET /api/v1/regions;
 *   3. region drives Iron-Rule-4 scoping, so a mistyped UUID silently hands
 *      a rep somebody else's book — and on a freshly-provisioned org there is
 *      no "other user" to copy a UUID from at all, so user creation
 *      dead-ended.
 *
 * These tests pin the picker, the region the server actually returned being
 * preselected BY NAME, and the inline create path for an org with no regions.
 */
import { describe, it, expect, vi, beforeAll, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { UserEditDialog } from './Settings';

const REGION_A = { id: 'aaaaaaaa-0000-4000-8000-000000000001', code: 'IN', name: 'India', default_currency: 'INR' };
const REGION_B = { id: 'bbbbbbbb-0000-4000-8000-000000000002', code: 'US', name: 'United States', default_currency: 'USD' };

const listRegions = vi.fn();
const getUser = vi.fn();

// RegionPicker reads the signed-in actor from context to scope its options
// (one place, so no call site can forget). This dialog takes the actor as
// PROPS, so rendering it bare threw "useAuth must be used within
// AuthProvider" — the same idiom the deal-dialog tests use fixes it.
vi.mock('@/contexts/AuthContext', () => ({
  useAuth: () => ({ user: { id: 'actor-1', role: 'org_admin', region_id: null } }),
}));

vi.mock('@/lib/api/endpoints', () => ({
  Regions: {
    list: (...a: unknown[]) => listRegions(...a),
    create: vi.fn(),
  },
  Users: {
    get: (...a: unknown[]) => getUser(...a),
    create: vi.fn(),
    update: vi.fn(),
    directory: vi.fn().mockResolvedValue([]),
  },
  Accounts: { list: vi.fn() },
  Contacts: { list: vi.fn() },
  Leads: { list: vi.fn() },
  Opportunities: { list: vi.fn() },
  ServiceOfferings: { list: vi.fn() },
}));

// Radix overlays drive off Pointer Events, which jsdom does not implement.
beforeAll(() => {
  Element.prototype.hasPointerCapture = () => false;
  Element.prototype.setPointerCapture = () => {};
  Element.prototype.releasePointerCapture = () => {};
  Element.prototype.scrollIntoView = () => {};
  if (!('PointerEvent' in window)) {
    (window as unknown as { PointerEvent: unknown }).PointerEvent = MouseEvent;
  }
  // Radix Popover measures its trigger to position the panel; jsdom has no
  // ResizeObserver, so opening the picker throws without this stub.
  if (!('ResizeObserver' in window)) {
    (window as unknown as { ResizeObserver: unknown }).ResizeObserver = class {
      observe() {} unobserve() {} disconnect() {}
    };
  }
});

vi.setConfig({ testTimeout: 20_000 });

const renderDialog = (userId: string | null = null) =>
  render(
    <UserEditDialog
      open
      onOpenChange={() => {}}
      userId={userId}
      actorUserId="actor-1"
      actorRegionId={REGION_A.id}
      onSaved={() => {}}
    />,
  );

describe('UserEditDialog — region', () => {
  beforeEach(() => {
    listRegions.mockReset().mockResolvedValue([REGION_A, REGION_B]);
    getUser.mockReset().mockResolvedValue({
      id: 'u-9', email: 'rep@example.com', first_name: 'Rep', last_name: 'Nine',
      role: 'sales_rep', region_id: REGION_B.id,
      is_active: true, is_locked: false, is_restricted_partner: false,
    });
  });
  afterEach(() => vi.restoreAllMocks());

  it('reads regions from the regions table rather than asking for a UUID', async () => {
    renderDialog();
    await waitFor(() => expect(listRegions).toHaveBeenCalled());
  });

  it('never renders a raw "Region ID (UUID)" text input', async () => {
    renderDialog();
    await waitFor(() => expect(listRegions).toHaveBeenCalled());
    expect(screen.queryByText(/Region ID \(UUID\)/i)).not.toBeInTheDocument();
    expect(
      screen.queryByPlaceholderText('00000000-0000-0000-0000-000000000000'),
    ).not.toBeInTheDocument();
  });

  it("preselects the edited user's own region BY NAME, not as a UUID", async () => {
    renderDialog('u-9');
    // The server said this user is in REGION_B — the trigger must say so in
    // words ("United States — US"). The old textbox printed the bare id.
    const trigger = await screen.findByTestId('picker-region');
    await waitFor(() => expect(trigger).toHaveTextContent(REGION_B.name));
    expect(trigger).not.toHaveTextContent(REGION_B.id);
  });

  it("defaults a NEW user to the admin's own region, by name", async () => {
    renderDialog(null);
    const trigger = await screen.findByTestId('picker-region');
    await waitFor(() => expect(trigger).toHaveTextContent(REGION_A.name));
  });

  it('offers inline region creation, so a fresh org is not a dead end', async () => {
    // The old copy ("copy from another user") assumed another user existed.
    // An org with zero regions must still be able to create its first one.
    listRegions.mockResolvedValue([]);
    renderDialog();
    const trigger = await screen.findByTestId('picker-region');
    // EntityPicker disables the trigger until its options have loaded.
    await waitFor(() => expect(trigger).not.toBeDisabled());
    fireEvent.click(trigger);   // Radix Popover opens on click
    expect(await screen.findByText(/add new region/i)).toBeInTheDocument();
  });
});
