/**
 * Staffing Leads, point 6 (2026-12-10, Srikanth & Narahari).
 *
 * - The list leads with a stacked chart of leads per stage, split Net-new /
 *   Existing MSA / Existing, no MSA - the server's counts - and a segment asks
 *   the SERVER for that stage and market.
 * - The market chips carry counts now that the server gives them.
 * - A lead's detail shows its Discovery (meetings, who held them, what was
 *   learned) and its Activity as "Who did what" with full names.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';

vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn(), message: vi.fn() } }));
vi.mock('@/contexts/AuthContext', () => ({ useAuth: () => ({ user: { id: 'u1', role: 'account_manager' } }) }));

const leads = vi.fn();
const getLead = vi.fn();
const leadDiscovery = vi.fn();
const timeline = vi.fn();
vi.mock('@/lib/api/endpoints', () => ({
  Staffing: {
    leads: (...a: unknown[]) => leads(...a),
    getLead: (...a: unknown[]) => getLead(...a),
    leadDiscovery: (...a: unknown[]) => leadDiscovery(...a),
  },
  StaffingScreens: {
    leadsSummary: vi.fn().mockResolvedValue({
      open: 5, new: 3, working: 2, unassigned: 0, closed_won: 1, closed_lost: 0, converted_into_requirements: 1,
      estimated_positions_open: 9, est_monthly_profit: null, est_hiring_fees: null, est_project_profit: null,
      open_leads: 5, leads_without_estimate: 5, accounts_with_leads: 2, total_accounts: 4, total: 6,
      by_type: {}, by_status: { new: 3, working: 2, closed_won: 1, closed_lost: 0 },
      by_stage_market: {
        new: { net_new: 2, existing_msa: 1, existing_no_msa: 0 },
        working: { net_new: 0, existing_msa: 1, existing_no_msa: 1 },
        closed_won: { net_new: 1, existing_msa: 0, existing_no_msa: 0 },
        closed_lost: { net_new: 0, existing_msa: 0, existing_no_msa: 0 },
      },
      status_labels: { new: 'New', working: 'First meeting / Discovery', closed_won: 'Closed Won', closed_lost: 'Closed Lost' },
      market_labels: { net_new: 'Net-new', existing_msa: 'Existing MSA', existing_no_msa: 'Existing, no MSA' },
    }),
    timeline: (...a: unknown[]) => timeline(...a),
  },
  Accounts: { get: vi.fn() },
  Contacts: { get: vi.fn() },
  SavedViews: { list: vi.fn().mockResolvedValue([]), save: vi.fn(), update: vi.fn(), remove: vi.fn() },
  Exports: { dataset: vi.fn() },
}));
vi.mock('@/components/staffing/StaffingForms', () => ({
  ConvertLeadDialog: () => null, RequirementDialog: () => null, StaffingLeadDialog: () => null,
}));
vi.mock('@/components/LogActivityModal', () => ({
  LogActivityModal: ({ open, initialType }: { open: boolean; initialType?: string }) =>
    open ? <div data-testid="log-modal">{initialType ?? 'any'}</div> : null,
}));
vi.mock('@/components/research/BriefButton', () => ({ BriefButton: () => null }));
vi.mock('@/components/research/NewsCard', () => ({ NewsCard: () => null }));

import StaffingLeads from './StaffingLeads';

const LEAD = {
  id: 'l1', subject: 'Cloud migration', status: 'working', status_label: 'First meeting / Discovery',
  staffing_type: 'tm_consulting', staffing_type_short: 'T&M', staffing_type_label: 'T&M / Consulting',
  lead_origin: 'sales_outreach', lead_origin_label: 'Sales outreach',
  lead_start: 'contact', lead_start_label: 'Contact', start_contact_id: 'c2', start_contact_name: 'Kevin Shaw',
  account_id: 'a1', account_name: 'Acme', hiring_manager_contact_id: null, hiring_manager_name: null,
  owner_user_id: 'u1', owner_name: 'Arjun Kumar', market: 'net_new', market_label: 'Net-new',
  estimated_positions: 2, created_at: '2026-12-01T00:00:00Z', requirements: [], description: null,
};

beforeEach(() => {
  leads.mockReset().mockResolvedValue({ items: [LEAD], total: 1, page: 1, page_size: 25 });
  getLead.mockReset().mockResolvedValue(LEAD);
  leadDiscovery.mockReset().mockResolvedValue({
    lead_id: 'l1',
    items: [{
      id: 'm1', occurred_at: '2026-12-03T10:00:00Z', is_future: false, subject: 'Intro',
      contact_id: 'c1', contact_name: 'Dana Brooks', held_by: 'Arjun Kumar',
      meeting_source: 'net_new_lead_list', meeting_source_label: 'Net-new lead list',
      pain_points: 'No cloud skills in house', upcoming_projects: 'Azure migration Q1', notes: null,
    }],
  });
  timeline.mockReset().mockResolvedValue([
    { kind: 'event', icon: 'status', title: 'Moved to First meeting / Discovery', detail: 'First meeting logged',
      actor: 'Arjun', actor_name: 'Arjun Kumar', at: '2026-12-03T10:00:00Z', is_future: false },
  ]);
});

const draw = (url = '/leads') => {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[url]}><StaffingLeads /></MemoryRouter>
    </QueryClientProvider>,
  );
};

describe('Staffing Leads — point 6', () => {
  it('charts leads per stage split by market, and a segment asks the server for them', async () => {
    draw();
    const chart = await screen.findByTestId('lead-stage-chart');
    expect(within(chart).getByTestId('lead-stage-total-new')).toHaveTextContent('3');
    expect(within(chart).getByTestId('lead-stage-total-working')).toHaveTextContent('2');
    expect(within(chart).getByText('First meeting / Discovery')).toBeInTheDocument();
    // A zero segment is not drawn; the named one carries its count in its name.
    expect(within(chart).queryByTestId('lead-stage-new-existing_no_msa')).toBeNull();
    const seg = within(chart).getByTestId('lead-stage-new-net_new');
    expect(seg).toHaveAccessibleName('New: 2 Net-new');
    fireEvent.click(seg);
    await waitFor(() => expect(leads).toHaveBeenLastCalledWith(
      expect.objectContaining({ status: 'new', market: 'net_new' }),
    ));
    expect(seg).toHaveAttribute('aria-pressed', 'true');
  });

  it('draws only the OPEN stages - no Closed Won / Closed Lost bars (2026-12-11)', async () => {
    draw();
    const chart = await screen.findByTestId('lead-stage-chart');
    expect(within(chart).getByTestId('lead-stage-new')).toBeInTheDocument();
    expect(within(chart).getByTestId('lead-stage-working')).toBeInTheDocument();
    // The test data holds a Closed Won lead, so its bar would have a total.
    expect(within(chart).queryByTestId('lead-stage-closed_won')).toBeNull();
    expect(within(chart).queryByTestId('lead-stage-closed_lost')).toBeNull();
    expect(within(chart).queryByText('Closed Won')).toBeNull();
    // Closed leads are still one click away, outside the chart.
    expect(screen.getAllByText(/Closed Won/).length).toBeGreaterThan(0);
    // ...and the card says what they became in today's word (2026-12-11).
    expect(screen.getByText('into 1 opportunity')).toBeInTheDocument();
    expect(screen.queryByText(/requirements?\b/)).toBeNull();
  });

  it('counts the market chips from the server grid, and shows Started from', async () => {
    draw();
    await screen.findByText('Cloud migration');
    expect(screen.getByRole('button', { name: /^Net-new\s*3$/ })).toBeInTheDocument();
    expect(screen.getByText('Started from', { selector: 'th *, th' })).toBeInTheDocument();
  });

  it('shows no estimate boxes on a lead without one, and the boxes when it has one (2026-12-11)', async () => {
    draw('/leads?lead_id=l1');
    await screen.findByTestId('lead-discovery');
    expect(screen.queryByTestId('lead-estimate')).toBeNull();
    expect(screen.queryByText(/No estimate yet/)).toBeNull();
    expect(screen.queryByText('Est. bill rate')).toBeNull();
  });

  it('shows the estimate boxes when the lead has rates', async () => {
    getLead.mockResolvedValue({ ...LEAD, est_bill_rate: 120, est_pay_rate: 91, est_profit_per_hour: 29, est_margin: 0.24 });
    draw('/leads?lead_id=l1');
    const est = await screen.findByTestId('lead-estimate');
    expect(est).toHaveTextContent('Est. bill rate');
    expect(est).toHaveTextContent('Est. pay rate');
  });

  it('hides Est. bill and Est. pay in the list by default, keeps Est. profit', async () => {
    draw();
    await screen.findByText('Cloud migration');
    const headers = screen.getAllByRole('columnheader').map((h) => h.textContent ?? '');
    expect(headers.some((h) => /Est\. bill/.test(h))).toBe(false);
    expect(headers.some((h) => /Est\. pay/.test(h))).toBe(false);
    expect(headers.some((h) => /Est\. profit/.test(h))).toBe(true);
  });

  it('shows Discovery on the lead and names who did what in full', async () => {
    draw('/leads?lead_id=l1');
    const disc = await screen.findByTestId('lead-discovery');
    await waitFor(() => expect(disc).toHaveTextContent('Held by Arjun Kumar'));
    expect(disc).toHaveTextContent('with Dana Brooks');
    expect(disc).toHaveTextContent('No cloud skills in house');
    expect(disc).toHaveTextContent('Azure migration Q1');
    expect(screen.getByText(/Started from: contact \(Kevin Shaw\)/)).toBeInTheDocument();
    expect(await screen.findByText('Who did what')).toBeInTheDocument();
    expect(await screen.findByText(/First meeting logged · Arjun Kumar/)).toBeInTheDocument();
    // "Log discovery meeting" opens Log activity already set to a meeting.
    fireEvent.click(screen.getByTestId('log-discovery-meeting'));
    expect(screen.getByTestId('log-modal')).toHaveTextContent('meeting');
  });
});
