/**
 * A deal with no Expected Close is INVISIBLE to the forecast — say so.
 *
 * Found live 2026-07-28: a dev opportunity showed 100k of value but the
 * forecast read 0. The weighted-pipeline query filters on
 * `expected_close_date` falling inside the fiscal-year bounds
 * (target_forecast_service) and NULL fails that comparison, so a dateless deal
 * contributes nothing to the forecast — with no feedback anywhere in the UI.
 *
 * Clearing the date is DELIBERATELY allowed (see EditDealDrawer.clearDate.test)
 * and the API accepts null, so the fix is disclosure, not validation: the note
 * must appear exactly when the date is absent, and stay out of the way when it
 * is set.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';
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

const baseOpp = (expectedClose: string | null) => ({
  id: 'opp-1', name: 'TechCorp Legacy Replatform',
  value: 850000, currency: 'USD', probability: 0, stage: 'closing',
  expectedClose, notes: '', regionId: '', serviceOfferingId: '',
  primaryContactId: '', accountId: 'acc-1',
}) as never;

const NOTE = /excluded from the forecast/i;

beforeEach(() => {
  Object.values(api).forEach((f) => f.mockReset());
  api.get.mockResolvedValue({ engagement_type: '' });
});

describe('EditDealDrawer — forecast-exclusion note on Expected Close', () => {
  it('warns when the deal has NO expected close date', () => {
    renderDrawer(baseOpp(null));
    expect(screen.getByText(NOTE)).toBeInTheDocument();
  });

  it('stays silent when a date IS set — no nagging on a healthy deal', () => {
    renderDrawer(baseOpp('2026-09-30'));
    expect(screen.queryByText(NOTE)).not.toBeInTheDocument();
  });
});
