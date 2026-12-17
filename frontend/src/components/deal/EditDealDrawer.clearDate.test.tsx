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

const api = Opportunities as unknown as Record<string, ReturnType<typeof vi.fn>>;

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
  api.get.mockResolvedValue({ engagement_type: '' });
  api.updateDetails.mockResolvedValue({ ...(OPP as object), expectedClose: null });
});

describe('EditDealDrawer — clearing Expected Close', () => {
  it('offers a clear control once a date is set, and PATCHes an explicit null', async () => {
    renderDrawer(OPP);

    fireEvent.click(screen.getByRole('button', { name: /July 13, 2026/ }));
    const clear = await screen.findByRole('button', { name: 'Clear date' }, { timeout: 15_000 });
    fireEvent.click(clear);

    await waitFor(() => expect(screen.getByText('Pick a date')).toBeInTheDocument(), { timeout: 15_000 });

    fireEvent.click(screen.getByRole('button', { name: /Save/i }));
    await waitFor(() => expect(api.updateDetails).toHaveBeenCalled(), { timeout: 15_000 });
    const body = api.updateDetails.mock.calls[0][1];
    expect('expected_close_date' in body).toBe(true);
    expect(body.expected_close_date).toBeNull();
  }, 30_000);

  it('shows no clear control when there is no date to clear', async () => {
    renderDrawer({ ...(OPP as object), expectedClose: null });
    fireEvent.click(screen.getByRole('button', { name: /Pick a date/ }));
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Clear date' })).toBeNull(), { timeout: 15_000 });
  }, 30_000);
});
