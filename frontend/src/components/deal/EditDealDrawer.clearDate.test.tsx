/**
 * Expected Close must be clearable back to null.
 *
 * Found live: the date was one-way. `onSelect={(d) => { if (d) … }}` swallowed
 * react-day-picker's DESELECT (which arrives as `undefined`), and there was no
 * explicit clear control — so once a close date was set it could never be
 * removed from the UI, even though the field is optional and the API accepts
 * `expected_close_date: null`.
 *
 * NOTE on timeouts: the date lives behind an animated Radix popover, which in
 * jsdom under parallel suite load can take seconds to mount. The waits below
 * carry explicit headroom so this is a test of BEHAVIOUR, not a race against
 * animation frames.
 *
 * The PATCH body is a minimal diff, so the real risk is subtle: clearing must
 * send an explicit `null`, not omit the key (an omitted key means "leave it
 * alone" server-side, so the old date would silently survive).
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';

vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
vi.mock('@/contexts/AuthContext', () => ({
  useAuth: () => ({ user: { role: 'sales_manager' } }),
}));
vi.mock('@/lib/api/endpoints', () => ({
  Opportunities: { updateDetails: vi.fn(), changeStage: vi.fn(), get: vi.fn() },
}));
vi.mock('@/lib/api/adapters', () => ({
  toOpportunity: (r: unknown) => r,
  isStageRegression: () => false,
}));
// The pickers and quick-create modals are not under test and pull in their own
// endpoints; stub them so this stays a test of the DATE control.
vi.mock('@/components/pickers', () => ({
  RegionPicker: () => null,
  ContactPicker: () => null,
  ServiceOfferingPicker: () => null,
  // Owner reassignment (2026-08-25) — the drawer renders a UserPicker for
  // manager+ actors, so the mock has to expose it or the render throws.
  UserPicker: () => null,
}));
vi.mock('@/components/shared/ContactQuickCreateModal', () => ({ ContactQuickCreateModal: () => null }));
vi.mock('@/components/shared/RegionQuickCreateModal', () => ({ RegionQuickCreateModal: () => null }));
vi.mock('@/components/shared/OfferingQuickCreateModal', () => ({ OfferingQuickCreateModal: () => null }));

import { EditDealDrawer } from './EditDealDrawer';
import { Opportunities } from '@/lib/api/endpoints';

const api = Opportunities as unknown as Record<string, ReturnType<typeof vi.fn>>;

/** Same provider wrapping the app uses (pattern from EntityKpiStrip.test). */
const renderDrawer = (opp: unknown) => {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <EditDealDrawer
          open opportunity={opp as never} onClose={() => {}} onSaved={() => {}}
        />
      </MemoryRouter>
    </QueryClientProvider>,
  );
};

const OPP = {
  id: 'opp-1', name: 'TechCorp Legacy Replatform',
  value: 850000, currency: 'USD', probability: 0, stage: 'closing',
  expectedClose: '2026-07-13', notes: '', regionId: '', serviceOfferingId: '',
  primaryContactId: '', accountId: 'acc-1',
} as never;

beforeEach(() => {
  Object.values(api).forEach((f) => f.mockReset());
  // The drawer prefills engagement_type from a single-get on mount.
  api.get.mockResolvedValue({ engagement_type: '' });
  api.updateDetails.mockResolvedValue({ ...(OPP as object), expectedClose: null });
});

describe('EditDealDrawer — clearing Expected Close', () => {
  it('offers a clear control once a date is set, and PATCHes an explicit null', async () => {
    renderDrawer(OPP);

    // The trigger shows the current date; open it.
    fireEvent.click(screen.getByRole('button', { name: /July 13, 2026/ }));
    const clear = await screen.findByRole('button', { name: 'Clear date' }, { timeout: 15_000 });
    fireEvent.click(clear);

    // Trigger falls back to the placeholder — the value really is empty.
    await waitFor(() => expect(screen.getByText('Pick a date')).toBeInTheDocument(), { timeout: 15_000 });

    fireEvent.click(screen.getByRole('button', { name: /Save/i }));
    await waitFor(() => expect(api.updateDetails).toHaveBeenCalled(), { timeout: 15_000 });
    const body = api.updateDetails.mock.calls[0][1];
    // Explicit null, not an omitted key — otherwise the server keeps the date.
    expect('expected_close_date' in body).toBe(true);
    expect(body.expected_close_date).toBeNull();
  }, 30_000);

  it('shows no clear control when there is no date to clear', async () => {
    renderDrawer({ ...(OPP as object), expectedClose: null });
    fireEvent.click(screen.getByRole('button', { name: /Pick a date/ }));
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Clear date' })).toBeNull(), { timeout: 15_000 });
  }, 30_000);
});
