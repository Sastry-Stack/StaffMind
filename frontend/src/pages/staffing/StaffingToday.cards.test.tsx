/**
 * The top cards lead with the WORK - open leads, open opportunities,
 * positions won, meetings - and the account book follows (Manny, 2026-12-11
 * review: "put them on the other side and move the account stuff to the
 * right"; "I'd like to see the meetings ... by week and by month").
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

let scope: 'team' | 'mine' = 'team';
let period = 'quarter';
let starts: unknown[] = [];
let accts: unknown[] = [];
const dashboard = vi.fn();
vi.mock('@/lib/api/endpoints', () => ({
  StaffingScreens: {
    dashboard: (...a: unknown[]) => { dashboard(...a); return Promise.resolve({
      period, since: period === 'all' ? null : '2026-10-01T00:00:00Z',
      cards: {
        accounts: 31, with_agreement: 12, dormant: 4, dormant_after_days: 30,
        open_leads: 45, unassigned_leads: 2, open_requirements: 18, open_positions: 40,
        positions_won: 24, positions_lost: 8,
        meetings_scope: scope, meetings: 52, new_meetings: 18,
        new_leads: period === 'all' ? null : 8, new_requirements: period === 'all' ? null : 4,
      },
      requirements_by_type: { rows: [], total: 0 }, leads_by_status: { rows: [], total: 0 }, positions: { won: 24, lost: 8, open: 40 },
      money: {
        monthly_billing: null, monthly_profit: null, margin: null, roles_without_rates: 0, hiring_fees: null,
        possible_total: null, possible_monthly_profit: null, leads: { est_monthly_profit: null },
      },
      top_starts: starts, top_accounts_open: accts, top_positions_won: [],
    }); },
    myWork: () => Promise.resolve({ assigned_roles: [], open_seats_assigned: 0, owned_open_requirements: 0, honest_gaps: [] }),
  },
  Today: { layout: () => Promise.resolve({ widgets: [{ key: 'pipeline_counts', visible: true, span: 'full' }, { key: 'top_starts', visible: true, span: 'third' }, { key: 'top_accounts_open', visible: true, span: 'third' }] }) },
}));
vi.mock('@/lib/useOrgSettings', () => ({ useResearchEnabled: () => false }));
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

import StaffingToday from './StaffingToday';

const Where = () => <div data-testid="where">{useLocation().pathname + useLocation().search}</div>;

const mount = () => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <MemoryRouter initialEntries={['/today']}>
      <Routes>
        <Route path="/today" element={<StaffingToday />} />
        <Route path="/activities" element={<Where />} />
        <Route path="/requirements" element={<Where />} />
      </Routes>
    </MemoryRouter>
  </QueryClientProvider>,
);

beforeEach(() => { scope = 'team'; period = 'quarter'; starts = []; accts = []; dashboard.mockReset(); });

describe('Staffing Today - top cards', () => {
  it('lead with the work and the meetings; the account cards come after', async () => {
    mount();
    const cards = await screen.findByTestId('today-cards');
    const labels = within(cards).getAllByRole('link').map((b) => b.textContent ?? '');
    const order = ['Open leads', 'Open opportunities', 'Positions won', 'Meetings', 'New meetings',
      'Accounts', 'With agreement', 'Dormant'];
    expect(labels).toHaveLength(8);
    order.forEach((label, i) => expect(labels[i]).toContain(label));
  });

  it("the Head of Operations' cards count the team's meetings for the period and open exactly those", async () => {
    mount();
    const meetings = await screen.findByTestId('card-meetings');
    expect(meetings).toHaveTextContent('Meetings');
    expect(meetings).toHaveTextContent('52');
    expect(meetings).toHaveTextContent('held this quarter');
    expect(screen.getByTestId('card-new-meetings')).toHaveTextContent('net-new this quarter');
    fireEvent.click(screen.getByTestId('card-new-meetings'));
    expect(screen.getByTestId('where')).toHaveTextContent('/activities?meetings=quarter&new=1');
  });

  it('every period card says its period; open leads and opportunities add what is new in it', async () => {
    mount();
    expect(await screen.findByTestId('card-open-leads')).toHaveTextContent('+8 new this quarter · 2 not assigned');
    expect(screen.getByTestId('card-open-opportunities')).toHaveTextContent('+4 new this quarter · 40 open positions');
    expect(screen.getByTestId('card-positions-won')).toHaveTextContent('this quarter · 8 lost');
  });

  it('the Period dropdown re-asks the server, and all time drops the "new" line', async () => {
    mount();
    await screen.findByTestId('card-meetings');
    period = 'all';
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'all' } });
    await waitFor(() => expect(screen.getByTestId('card-meetings')).toHaveTextContent('held all time'));
    expect(dashboard).toHaveBeenLastCalledWith('all');
    expect(screen.getByTestId('card-open-leads')).toHaveTextContent('2 not assigned');
    expect(screen.getByTestId('card-open-leads')).not.toHaveTextContent('new');
  });

  it("an Account Executive's cards are their own and open their own", async () => {
    scope = 'mine';
    mount();
    const meetings = await screen.findByTestId('card-meetings');
    expect(meetings).toHaveTextContent('Your meetings');
    expect(screen.getByTestId('card-new-meetings')).toHaveTextContent('Your new meetings');
    fireEvent.click(meetings);
    expect(screen.getByTestId('where')).toHaveTextContent('/activities?meetings=quarter&mine=1');
  });
});

describe('Staffing Today - Starts leaders (2026-12-14)', () => {
  it('ranks starts by start date, shows the type mix, and opens the person\'s won positions', async () => {
    starts = [{ rank: 1, user_id: 'u1', name: 'Arjun Kumar', count: 4,
      mix: [{ type: 'tm_consulting', label: 'T&M', count: 2 }, { type: 'full_time', label: 'Full-Time', count: 1 },
        { type: 'sow_package', label: 'SOW', count: 1 }] }];
    mount();
    expect(await screen.findByText('Starts leaders')).toBeInTheDocument();
    expect(screen.getByTestId('starts-basis')).toHaveTextContent('by start date');
    expect(screen.queryByText('Top by leads closed won')).toBeNull();
    expect(screen.getByTestId('starts-mix-u1')).toHaveTextContent('2 T&M · 1 Full-Time · 1 SOW');
    fireEvent.click(screen.getByText('Arjun Kumar'));
    expect(screen.getByTestId('where')).toHaveTextContent('/requirements?owner=u1&outcome=won');
  });
});

describe('Staffing Today - Open reqs by account (2026-12-14)', () => {
  it('counts reqs, keeps positions beside them, and shows the types under the account', async () => {
    accts = [{ account_id: 'a1', name: 'Nimble Solutions', open_reqs: 3, open: 15, possible_monthly_profit: 25600,
      mix: [{ type: 'tm_consulting', label: 'T&M', count: 2 }, { type: 'full_time', label: 'Full-Time', count: 1 }] }];
    mount();
    expect(await screen.findByText('Open reqs by account')).toBeInTheDocument();
    expect(screen.queryByText('Top accounts by open positions')).toBeNull();
    expect(screen.getByText('Open reqs')).toBeInTheDocument();
    expect(screen.getByText('Pipeline / mo')).toBeInTheDocument();
    expect(screen.getByTestId('reqs-mix-a1')).toHaveTextContent('2 T&M · 1 Full-Time');
    const row = screen.getByText('Nimble Solutions').closest('tr')!;
    expect(row).toHaveTextContent(/3\s*15/);
  });
});
