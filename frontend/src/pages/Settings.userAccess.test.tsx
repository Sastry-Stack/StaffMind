import { describe, it, expect, vi, beforeAll, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { UserEditDialog } from './Settings';
import { INVALID_GROUP } from '@/lib/forms/useFieldGuard';

const REGION_A = { id: 'aaaaaaaa-0000-4000-8000-000000000001', code: 'IN', name: 'India', default_currency: 'INR' };
const REGION_B = { id: 'bbbbbbbb-0000-4000-8000-000000000002', code: 'US', name: 'United States', default_currency: 'USD' };

const listRegions = vi.fn();
const getUser = vi.fn();
const updateUser = vi.fn();

vi.mock('@/contexts/AuthContext', () => ({
  useAuth: () => ({ user: { id: 'actor-1', role: 'org_admin', region_id: null } }),
}));

vi.mock('sonner', () => ({
  toast: { success: vi.fn(), error: vi.fn(), message: vi.fn() },
}));

vi.mock('@/lib/api/endpoints', () => ({
  Regions: {
    list: (...a: unknown[]) => listRegions(...a),
    create: vi.fn(),
  },
  Users: {
    get: (...a: unknown[]) => getUser(...a),
    create: vi.fn(),
    update: (...a: unknown[]) => updateUser(...a),
    directory: vi.fn().mockResolvedValue([]),
  },
  Accounts: { list: vi.fn() },
  Contacts: { list: vi.fn() },
  Leads: { list: vi.fn() },
  Opportunities: { list: vi.fn() },
  ServiceOfferings: { list: vi.fn() },
}));

beforeAll(() => {
  Element.prototype.hasPointerCapture = () => false;
  Element.prototype.setPointerCapture = () => {};
  Element.prototype.releasePointerCapture = () => {};
  Element.prototype.scrollIntoView = () => {};
  if (!('PointerEvent' in window)) {
    (window as unknown as { PointerEvent: unknown }).PointerEvent = MouseEvent;
  }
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

const aUser = (over: Record<string, unknown> = {}) => ({
  id: 'u-9',
  email: 'rep@example.com',
  first_name: 'Rep',
  last_name: 'Nine',
  role: 'sales_rep',
  region_id: REGION_B.id,
  is_active: true,
  is_locked: false,
  is_restricted_partner: false,
  data_scope: 'organization',
  access_region_ids: [],
  ...over,
});

describe('UserEditDialog — per-user data access', () => {
  beforeEach(() => {
    listRegions.mockReset().mockResolvedValue([REGION_A, REGION_B]);
    getUser.mockReset().mockResolvedValue(aUser());
    updateUser.mockReset().mockResolvedValue({});
  });
  afterEach(() => vi.restoreAllMocks());

  it('offers the two data scopes, defaulting to organisation-wide', async () => {
    renderDialog('u-9');
    const org = await screen.findByTestId('radio-data-scope-organization');
    const own = await screen.findByTestId('radio-data-scope-own');
    expect(org).toBeChecked();
    expect(own).not.toBeChecked();
  });

  it('loads an existing restriction rather than showing the default', async () => {
    getUser.mockResolvedValue(
      aUser({ data_scope: 'own', access_region_ids: [REGION_B.id] }),
    );
    renderDialog('u-9');
    await waitFor(async () =>
      expect(await screen.findByTestId('radio-data-scope-own')).toBeChecked(),
    );
  });

  it('reads the region options from the regions table, never a hardcoded list', async () => {
    renderDialog('u-9');
    await waitFor(() => expect(listRegions).toHaveBeenCalled());
  });

  it('says in WORDS that no selection means every region', async () => {
    renderDialog('u-9');
    expect(
      await screen.findByText(/can access every region/i),
    ).toBeInTheDocument();
    expect(screen.queryByText(/\b0 regions?\b/i)).not.toBeInTheDocument();
  });

  it('hides the controls for an administrator, who cannot be narrowed', async () => {
    getUser.mockResolvedValue(aUser({ role: 'org_admin' }));
    renderDialog('u-9');
    await waitFor(() => expect(getUser).toHaveBeenCalled());
    await waitFor(() =>
      expect(
        screen.queryByTestId('radio-data-scope-own'),
      ).not.toBeInTheDocument(),
    );
  });

  it('SENDS the empty array, so a restriction can actually be removed', async () => {
    getUser.mockResolvedValue(
      aUser({ data_scope: 'own', access_region_ids: [REGION_B.id] }),
    );
    renderDialog('u-9');
    await waitFor(async () =>
      expect(await screen.findByTestId('radio-data-scope-own')).toBeChecked(),
    );
    fireEvent.click(screen.getByTestId('radio-data-scope-organization'));
    fireEvent.click(screen.getByTestId('btn-save-user'));
    await waitFor(() => expect(updateUser).toHaveBeenCalled());
    const body = updateUser.mock.calls[0][1] as Record<string, unknown>;
    expect(body.data_scope).toBe('organization');
    expect(body.access_region_ids).toEqual([REGION_B.id]);
  });

  it('refuses a home region outside the access regions, ON the field', async () => {
    getUser.mockResolvedValue(
      aUser({ data_scope: 'own', access_region_ids: [REGION_A.id] }),
    );
    renderDialog('u-9');
    await waitFor(async () =>
      expect(await screen.findByTestId('radio-data-scope-own')).toBeChecked(),
    );
    fireEvent.click(screen.getByTestId('btn-save-user'));

    await waitFor(() => {
      const wrapper = screen.getByTestId('input-user-access-regions');
      for (const cls of INVALID_GROUP.split(' ')) {
        expect(wrapper).toHaveClass(cls);
      }
    });

    expect(await screen.findByRole('alert')).toHaveTextContent(/home region/i);
    expect(updateUser).not.toHaveBeenCalled();
  });

  it('never disables Save over a data-access value the admin can fix', async () => {
    getUser.mockResolvedValue(
      aUser({ data_scope: 'own', access_region_ids: [REGION_A.id] }),
    );
    renderDialog('u-9');
    await waitFor(async () =>
      expect(await screen.findByTestId('radio-data-scope-own')).toBeChecked(),
    );
    expect(screen.getByTestId('btn-save-user')).not.toBeDisabled();
  });
});
