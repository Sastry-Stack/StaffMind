/**
 * AE ramp fields (0113) on the Edit/Create User dialog: Hire date + Reports to.
 *
 * Pinned: they exist for Talent Solutions only (and a Services user never
 * sends them); the hire date explains itself as tenure + cohort; an edit sends
 * a key only when it changed, and `null` — not an omitted key — when a value
 * is cleared (on PATCH an omitted key means "leave alone"); a server refusal
 * lands on the field it names.
 */
import { describe, it, expect, vi, beforeAll, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { UserEditDialog } from './Settings';

const REGION = { id: 'aaaaaaaa-0000-4000-8000-000000000001', code: 'IN', name: 'India', default_currency: 'INR' };

const getUser = vi.fn();
const updateUser = vi.fn();
const createUser = vi.fn();
const directory = vi.fn();

vi.mock('@/contexts/AuthContext', () => ({
  useAuth: () => ({ user: { id: 'actor-1', role: 'org_admin', region_id: null }, isLoading: false }),
}));
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn(), message: vi.fn() } }));
vi.mock('@/lib/api/endpoints', () => ({
  Regions: { list: vi.fn().mockResolvedValue([]), create: vi.fn() },
  Users: {
    get: (...a: unknown[]) => getUser(...a),
    create: (...a: unknown[]) => createUser(...a),
    update: (...a: unknown[]) => updateUser(...a),
    directory: (...a: unknown[]) => directory(...a),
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
  if (!('ResizeObserver' in window)) {
    (window as unknown as { ResizeObserver: unknown }).ResizeObserver = class {
      observe() {} unobserve() {} disconnect() {}
    };
  }
});

vi.setConfig({ testTimeout: 20_000 });

const person = (id: string, name: string, over: Record<string, unknown> = {}) => ({
  id, email: `${id}@x.com`, first_name: name, last_name: 'X', full_name: `${name} X`,
  role: 'staffing_head', region_id: REGION.id, is_active: true, approval_status: 'approved',
  ...over,
});

const aUser = (over: Record<string, unknown> = {}) => ({
  id: 'u-9', email: 'ae@example.com', first_name: 'Ae', last_name: 'Nine',
  role: 'account_manager', division: 'staffing', region_id: REGION.id,
  is_active: true, is_locked: false, is_restricted_partner: false,
  data_scope: 'organization', access_region_ids: [],
  hire_date: '2026-08-01', reports_to_user_id: 'mgr-1',
  ...over,
});

const renderDialog = (userId: string | null) =>
  render(
    <UserEditDialog
      open
      onOpenChange={() => {}}
      userId={userId}
      actorUserId="actor-1"
      actorRegionId={REGION.id}
      onSaved={() => {}}
    />,
  );

beforeEach(() => {
  getUser.mockReset().mockResolvedValue(aUser());
  updateUser.mockReset().mockResolvedValue({});
  createUser.mockReset().mockResolvedValue({});
  directory.mockReset().mockResolvedValue([
    person('mgr-1', 'Maya'),
    person('mgr-2', 'Ravi'),
    person('u-9', 'Ae'),
    person('gone', 'Old', { is_active: false }),
  ]);
});

describe('UserEditDialog — AE ramp fields', () => {
  it('shows Hire date and Reports to for Talent Solutions, with tenure and cohort', async () => {
    renderDialog('u-9');
    const hire = (await screen.findByTestId('input-user-hire-date')) as HTMLInputElement;
    await waitFor(() => expect(hire.value).toBe('2026-08-01'));
    expect(screen.getByTestId('user-hire-date-tenure')).toHaveTextContent(/^Day \d+ · cohort Days (1–90|91–180|181\+)$/);
    const select = screen.getByTestId('select-user-reports-to') as HTMLSelectElement;
    await waitFor(() => expect(select.value).toBe('mgr-1'));
    const options = Array.from(select.options).map((o) => o.value);
    // "Nobody" is first; the person being edited and inactive people are not offered.
    expect(options[0]).toBe('');
    expect(options).toContain('mgr-2');
    expect(options).not.toContain('u-9');
    expect(options).not.toContain('gone');
  });

  it('says how far away a future start is', async () => {
    renderDialog('u-9');
    const hire = await screen.findByTestId('input-user-hire-date');
    fireEvent.change(hire, { target: { value: '2099-01-01' } });
    expect(screen.getByTestId('user-hire-date-tenure')).toHaveTextContent(/^Starts in \d+ days$/);
  });

  it('hides both fields for a Services user, and does not send them', async () => {
    getUser.mockResolvedValue(aUser({ division: 'services', role: 'sales_rep' }));
    renderDialog('u-9');
    await waitFor(() => expect(getUser).toHaveBeenCalled());
    await waitFor(() =>
      expect((screen.getByTestId('select-user-division') as HTMLSelectElement).value).toBe('services'),
    );
    expect(screen.queryByTestId('input-user-hire-date')).not.toBeInTheDocument();
    expect(screen.queryByTestId('select-user-reports-to')).not.toBeInTheDocument();
    fireEvent.click(screen.getByTestId('btn-save-user'));
    await waitFor(() => expect(updateUser).toHaveBeenCalled());
    const body = updateUser.mock.calls[0][1];
    expect(body).not.toHaveProperty('hire_date');
    expect(body).not.toHaveProperty('reports_to_user_id');
  });

  it('sends reports_to_user_id: null when cleared, and leaves an unchanged hire date out', async () => {
    renderDialog('u-9');
    const select = (await screen.findByTestId('select-user-reports-to')) as HTMLSelectElement;
    await waitFor(() => expect(select.value).toBe('mgr-1'));
    fireEvent.change(select, { target: { value: '' } });
    fireEvent.click(screen.getByTestId('btn-save-user'));
    await waitFor(() => expect(updateUser).toHaveBeenCalled());
    const body = updateUser.mock.calls[0][1];
    expect(body.reports_to_user_id).toBeNull();
    expect(body).not.toHaveProperty('hire_date');
  });

  it('sends both on create for a Talent Solutions user', async () => {
    renderDialog(null);
    fireEvent.change(await screen.findByTestId('input-user-full-name'), { target: { value: 'New Ae' } });
    fireEvent.change(screen.getByTestId('input-user-email'), { target: { value: 'new@x.com' } });
    fireEvent.change(screen.getByTestId('select-user-division'), { target: { value: 'staffing' } });
    const hire = await screen.findByTestId('input-user-hire-date');
    fireEvent.change(hire, { target: { value: '2026-11-01' } });
    const select = screen.getByTestId('select-user-reports-to') as HTMLSelectElement;
    await waitFor(() => expect(Array.from(select.options).map((o) => o.value)).toContain('mgr-2'));
    fireEvent.change(select, { target: { value: 'mgr-2' } });
    fireEvent.click(screen.getByTestId('btn-save-user'));
    await waitFor(() => expect(createUser).toHaveBeenCalled());
    expect(createUser.mock.calls[0][0]).toMatchObject({
      division: 'staffing', hire_date: '2026-11-01', reports_to_user_id: 'mgr-2',
    });
  });

  it('puts a server reporting-loop refusal on Reports to', async () => {
    updateUser.mockRejectedValue({
      response: { data: { error: {
        message: 'That would make a reporting loop.',
        details: { field: 'reports_to_user_id', code: 'reports_to_loop' },
      } } },
    });
    renderDialog('u-9');
    const select = (await screen.findByTestId('select-user-reports-to')) as HTMLSelectElement;
    await waitFor(() => expect(select.value).toBe('mgr-1'));
    fireEvent.change(select, { target: { value: 'mgr-2' } });
    fireEvent.click(screen.getByTestId('btn-save-user'));
    await waitFor(() => expect(select).toHaveAttribute('aria-invalid', 'true'));
  });
});
