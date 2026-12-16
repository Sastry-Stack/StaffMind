/**
 * Renaming a deal from the Edit drawer.
 *
 * The name was write-once until 2026-10-28 — absent from the service, the
 * router payload and the schema — so a typo caught after save had no
 * correction path anywhere in the product.
 *
 * It was then added to the grid cell and the deal heading but NOT here, and
 * the gap was reported immediately: "once I am inside the opp -> click on edit
 * -> I don't see an option to edit the opp name". This drawer is where people
 * look, so this is the surface worth pinning.
 *
 * Two properties matter beyond "the field exists":
 *
 *   * a RESEND is not a rename. The PATCH body is a minimal diff, so an
 *     unchanged name must not appear in it at all — the same mistake that made
 *     `ContactService.update` refuse ordinary edits the same week.
 *   * a too-short name is refused HERE, with a sentence, rather than being
 *     posted so the API can answer 422 about a field the user can see.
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
vi.mock('@/components/pickers', () => ({
  RegionPicker: () => null,
  ContactPicker: () => null,
  ServiceOfferingPicker: () => null,
  UserPicker: () => null,
}));
vi.mock('@/components/shared/ContactQuickCreateModal', () => ({ ContactQuickCreateModal: () => null }));
vi.mock('@/components/shared/RegionQuickCreateModal', () => ({ RegionQuickCreateModal: () => null }));
vi.mock('@/components/shared/OfferingQuickCreateModal', () => ({ OfferingQuickCreateModal: () => null }));

import { EditDealDrawer } from './EditDealDrawer';
import { Opportunities } from '@/lib/api/endpoints';
import { toast } from 'sonner';

const api = Opportunities as unknown as Record<string, ReturnType<typeof vi.fn>>;

const OPP = {
  id: 'opp-1', name: 'TechCorp Legacy Replatform',
  value: 850000, currency: 'USD', probability: 0, stage: 'closing',
  expectedClose: null, notes: '', regionId: '', serviceOfferingId: '',
  primaryContactId: '', accountId: 'acc-1',
} as never;

const renderDrawer = (opp: unknown = OPP) => {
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

beforeEach(() => {
  Object.values(api).forEach((f) => f.mockReset());
  (toast.error as ReturnType<typeof vi.fn>).mockReset();
  api.get.mockResolvedValue({ engagement_type: '' });
  api.updateDetails.mockResolvedValue({ ...(OPP as object) });
});

describe('EditDealDrawer — renaming the deal', () => {
  it('offers the name, prefilled', async () => {
    renderDrawer();
    const field = await screen.findByTestId('input-deal-name');
    expect(field).toHaveValue('TechCorp Legacy Replatform');
  }, 30_000);

  it('PATCHes the new name', async () => {
    renderDrawer();
    fireEvent.change(await screen.findByTestId('input-deal-name'), {
      target: { value: 'TechCorp Platform Modernisation' },
    });
    fireEvent.click(screen.getByRole('button', { name: /Save/i }));

    await waitFor(() => expect(api.updateDetails).toHaveBeenCalled(), { timeout: 15_000 });
    expect(api.updateDetails.mock.calls[0][1].name).toBe('TechCorp Platform Modernisation');
  }, 30_000);

  it('does NOT send the name when it was not changed', async () => {
    // The body is a minimal diff. A resend is not a rename — and on the
    // contact form the equivalent round-trip was what refused ordinary edits.
    renderDrawer();
    await screen.findByTestId('input-deal-name');
    // Change something ELSE so there is a PATCH to inspect. The currency
    // select is used because the TCV input has no associated label.
    fireEvent.change(screen.getByDisplayValue('USD'), { target: { value: 'EUR' } });
    fireEvent.click(screen.getByRole('button', { name: /Save/i }));

    await waitFor(() => expect(api.updateDetails).toHaveBeenCalled(), { timeout: 15_000 });
    expect('name' in api.updateDetails.mock.calls[0][1]).toBe(false);
  }, 30_000);

  it('refuses a too-short name here rather than letting the API 422', async () => {
    renderDrawer();
    fireEvent.change(await screen.findByTestId('input-deal-name'), { target: { value: 'ab' } });
    fireEvent.click(screen.getByRole('button', { name: /Save/i }));

    await waitFor(() => expect(toast.error).toHaveBeenCalled(), { timeout: 15_000 });
    expect(api.updateDetails).not.toHaveBeenCalled();
  }, 30_000);
});
