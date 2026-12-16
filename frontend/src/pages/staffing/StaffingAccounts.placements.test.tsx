/**
 * Staffing Account — placement & recency figures (AE ramp, 0113).
 *
 * Every figure is the server's (`Staffing.accountPlacements`); the page only
 * lays it out. A failed read must SAY it failed — zeros would read as
 * "nobody working here", which is a claim, not an absence.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';

vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
vi.mock('@/contexts/AuthContext', () => ({ useAuth: () => ({ user: { id: 'u1', role: 'account_manager' } }) }));

const placements = vi.fn();
vi.mock('@/lib/api/endpoints', () => ({
  Staffing: { accountPlacements: (...a: unknown[]) => placements(...a) },
  StaffingScreens: {},
  Accounts: {},
  Contacts: {},
}));
vi.mock('@/components/staffing/StaffingForms', () => ({
  StaffingAccountDialog: () => null, StaffingContactDialog: () => null, StaffingLeadDialog: () => null, AGREEMENT_OPTIONS: [],
}));
vi.mock('@/components/LogActivityModal', () => ({ LogActivityModal: () => null }));
vi.mock('@/components/research/AccountBriefSnippet', () => ({ AccountBriefSnippet: () => null }));
vi.mock('@/components/research/BriefButton', () => ({ BriefButton: () => null }));
vi.mock('@/components/research/NewsCard', () => ({ NewsCard: () => null }));
vi.mock('@/components/research/FollowPill', () => ({ FollowPill: () => null, fetchFollowStatus: vi.fn() }));
vi.mock('@/lib/useOrgSettings', () => ({ useResearchEnabled: () => false }));

import { PlacementFigures } from './StaffingAccounts';

const DATA = {
  last_interview_on: '2026-11-30', days_since_interview: 7,
  last_deal_on: null, days_since_deal: null,
  consultants_working: 4, weekly_gp: 3200,
  rolloffs: 2, rolloff_weekly_gp: 1500, rolloff_first_end: '2026-12-20', rolloff_window_days: 30,
  fulltime_placements_qtd: 1, fulltime_fees_qtd: 18000,
  sow_running: 1, sow_profit_running: 40000, sow_last_end: '2027-03-31',
  quarter_start: '2026-10-01',
};

// Braces matter: a value returned from beforeEach is run as a teardown.
beforeEach(() => { placements.mockReset(); });

const draw = () => {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter><PlacementFigures accountId="acc-1" refreshKey={0} /></MemoryRouter>
    </QueryClientProvider>,
  );
};

describe('Staffing account — placement figures', () => {
  it('renders the server figures', async () => {
    placements.mockResolvedValue(DATA);
    draw();
    expect(await screen.findByTestId('placement-figures')).toBeInTheDocument();
    expect(placements).toHaveBeenCalledWith('acc-1');
    expect(screen.getByText('Last interview')).toBeInTheDocument();
    expect(screen.getByText('Nov 30')).toBeInTheDocument();
    expect(screen.getByText('7 days ago')).toBeInTheDocument();
    // No deal yet is said, not shown as a date or a zero.
    expect(screen.getByText('None yet')).toBeInTheDocument();
    expect(screen.getByText('Consultants working (T&M + Ent.)')).toBeInTheDocument();
    expect(screen.getByText('4')).toBeInTheDocument();
    expect(screen.getByText(/\/ week GP/)).toBeInTheDocument();
    expect(screen.getByText('Roll-offs ≤ 30 days')).toBeInTheDocument();
    expect(screen.getByText('end Dec 20')).toBeInTheDocument();
    expect(screen.getByText(/\/ week at stake/)).toBeInTheDocument();
    expect(screen.getByText(/hiring fees/)).toBeInTheDocument();
    expect(screen.getByText(/profit · ends Mar 31/)).toBeInTheDocument();
  });

  it('a failed load says so and renders no zeros', { timeout: 10000 }, async () => {
    placements.mockRejectedValue(new Error('boom'));
    draw();
    // useRemoteData retries once (with react-query's back-off) before giving up.
    expect(await screen.findByRole('alert', {}, { timeout: 5000 })).toHaveTextContent("Couldn't load this account's placement figures.");
    expect(screen.queryByTestId('placement-figures')).toBeNull();
    expect(screen.getByRole('button', { name: 'Try again' })).toBeInTheDocument();
  });
});
