/**
 * Staffing Leads — Net-new / MSA (AE ramp, 0113).
 *
 * The server derives each lead's market from its account and filters on it.
 * The list must therefore ASK for the filter (`market=` on Staffing.leads) —
 * never narrow the rows it was given — and show the server's label, which is a
 * different fact from Source (how the lead came in).
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';

vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
vi.mock('@/contexts/AuthContext', () => ({ useAuth: () => ({ user: { id: 'u1', role: 'account_manager' } }) }));

const leads = vi.fn();
vi.mock('@/lib/api/endpoints', () => ({
  Staffing: { leads: (...a: unknown[]) => leads(...a) },
  StaffingScreens: {
    leadsSummary: vi.fn().mockResolvedValue({
      open: 1, new: 1, working: 0, unassigned: 0, closed_won: 0, converted_into_requirements: 0,
      estimated_positions_open: 2, est_monthly_profit: null, est_hiring_fees: null, est_project_profit: null,
      open_leads: 1, leads_without_estimate: 1, accounts_with_leads: 1, total_accounts: 1, total: 1,
      by_type: {}, by_status: {},
    }),
  },
  Accounts: { get: vi.fn() },
  Contacts: { get: vi.fn() },
  SavedViews: { list: vi.fn().mockResolvedValue([]), save: vi.fn(), update: vi.fn(), remove: vi.fn() },
  Exports: { dataset: vi.fn() },
}));
vi.mock('@/components/staffing/StaffingForms', () => ({
  ConvertLeadDialog: () => null, RequirementDialog: () => null, StaffingLeadDialog: () => null,
}));
vi.mock('@/components/LogActivityModal', () => ({ LogActivityModal: () => null }));
vi.mock('@/components/research/BriefButton', () => ({ BriefButton: () => null }));
vi.mock('@/components/research/NewsCard', () => ({ NewsCard: () => null }));

import StaffingLeads from './StaffingLeads';

const ROW = {
  id: 'l1', subject: 'Cloud migration', status: 'new', status_label: 'New', staffing_type: 'tm',
  staffing_type_short: 'T&M', lead_origin_label: 'Referral', account_name: 'Acme',
  market: 'existing_msa', market_label: 'Existing MSA', estimated_positions: 2, created_at: '2026-12-01T00:00:00Z',
};

beforeEach(() => {
  leads.mockReset().mockResolvedValue({ items: [ROW], total: 1, page: 1, page_size: 25 });
});

const draw = (url = '/leads') => {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[url]}><StaffingLeads /></MemoryRouter>
    </QueryClientProvider>,
  );
};

describe('Staffing Leads — Net-new / MSA', () => {
  it('renders the server label in its own column, beside Source', async () => {
    draw();
    expect(await screen.findByText('Cloud migration')).toBeInTheDocument();
    expect(screen.getByText('Net-new / MSA', { selector: 'th *, th' })).toBeInTheDocument();
    // "Existing MSA" is also a chip label; the cell is the pill in the row.
    expect(screen.getAllByText('Existing MSA').length).toBeGreaterThan(1);
    expect(screen.getByText('Referral')).toBeInTheDocument();
  });

  it('a market chip asks the SERVER for that market', async () => {
    draw();
    await screen.findByText('Cloud migration');
    expect(leads.mock.calls[0][0].market).toBeUndefined();
    fireEvent.click(screen.getByRole('button', { name: /^Net-new$/ }));
    await waitFor(() => expect(leads).toHaveBeenLastCalledWith(expect.objectContaining({ market: 'net_new' })));
  });

  it('reads the market from the URL', async () => {
    draw('/leads?market=existing_no_msa');
    await waitFor(() => expect(leads).toHaveBeenCalledWith(expect.objectContaining({ market: 'existing_no_msa' })));
  });
});
