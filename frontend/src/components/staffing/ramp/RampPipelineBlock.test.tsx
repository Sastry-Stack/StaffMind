/**
 * Pipeline by stage. Every figure (projected, won, target, gap) is the
 * server's; the block must print the open-leads row under the label the server
 * gave it, a "total → projected" sub-heading on every money column, NO Win %
 * column (2026-12-09 — it stays a setting), the total row, the policy
 * footnote, Positions counts and funnel bars that open the rows they count,
 * one target card per kind of money the type can hold, and ask again when a
 * type or period is picked.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import type { StaffingRampPipeline } from '@/lib/api/endpoints';

const rampPipeline = vi.fn();
const rampPipelineRoles = vi.fn();
vi.mock('@/lib/api/endpoints', () => ({
  Staffing: {
    rampPipeline: (...a: unknown[]) => rampPipeline(...a),
    rampPipelineRoles: (...a: unknown[]) => rampPipelineRoles(...a),
  },
}));

const ROLES = {
  stage: 'released', label: 'Opportunity released (Open / Sourcing)', stages: ['open', 'sourcing'],
  staffing_type: null, scope: 'all', total: 2, page: 1, page_size: 25,
  totals: { roles: 2, open_positions: 3, weekly_gp: 2000, projected_weekly_gp: 1000, hiring_fees: 0, projected_hiring_fees: 0, sow_profit: 0, projected_sow_profit: 0 },
  items: [
    { role_id: 'r1', role_title: 'Backend Engineer', requirement_id: 'q1', short_id: 'REQ-0009', requirement_title: 'Platform team',
      account_id: 'a1', account_name: 'Redwood', owner_user_id: 'u1', owner_name: 'Omar Haddad', staffing_type: 'tm_consulting',
      staffing_type_short: 'T&M', stage: 'sourcing', open_positions: 2, total_positions: 2, days_in_stage: 4,
      weekly_gp: 2000, projected_weekly_gp: 1000, hiring_fees: null, projected_hiring_fees: null, sow_profit: null, projected_sow_profit: null },
    { role_id: 'r2', role_title: 'Head of Security', requirement_id: 'q2', short_id: 'REQ-0001', requirement_title: 'Head of Cybersecurity',
      account_id: 'a2', account_name: 'Cobalt', owner_user_id: 'u2', owner_name: 'Jordan Vance', staffing_type: 'full_time',
      staffing_type_short: 'Full-Time', stage: 'open', open_positions: 1, total_positions: 1, days_in_stage: 9,
      weekly_gp: null, projected_weekly_gp: null, hiring_fees: 30600, projected_hiring_fees: 15300, sow_profit: null, projected_sow_profit: null },
  ],
};

import { RampPipelineBlock, positionsHref } from './RampPipelineBlock';

const empty = { weekly_gp: null, weighted_weekly_gp: null, hiring_fees: null, weighted_hiring_fees: null, sow_profit: null, weighted_sow_profit: null };
const DATA: StaffingRampPipeline = {
  period: 'week', period_start: '2026-12-07', today: '2026-12-09', won_seats: 2,
  targets: [
    { key: 'weekly_gp', label: 'Weekly GP (T&M + Enterprise)', target: 1000, target_set: true, target_basis: 'week',
      won: 200, projected: 80, counts_projected: true, covered: 280, gap: 720, pct: 28, won_pct: 20 },
    { key: 'hiring_fees', label: 'Hiring fees (Full-Time)', target: null, target_set: false, target_basis: 'quarter',
      won: 0, projected: 0, counts_projected: true, covered: 0, gap: null, pct: null, won_pct: null },
    { key: 'sow_profit', label: 'SOW profit', target: 100, target_set: true, target_basis: 'quarter',
      won: 150, projected: 0, counts_projected: true, covered: 150, gap: 0, pct: 150, won_pct: 150 },
  ],
  staffing_type: null, scope: 'all', owner_user_id: null, win_pct_source: 'org_policy',
  rows: [
    { key: 'leads', label: 'Open leads (estimates)', stages: [], win_pct: 10, seats: 4, count: 2, avg_days_in_stage: 9, ...empty, weekly_gp: 800, weighted_weekly_gp: 80 },
    { key: 'released', label: 'Req released (Open / Sourcing)', stages: ['open', 'sourcing'], win_pct: 50, seats: 3, count: 1, avg_days_in_stage: 5, ...empty },
    { key: 'interviews', label: 'Interviews', stages: ['submitted', 'interviewing'], win_pct: 75, seats: 1, count: 1, avg_days_in_stage: null, ...empty },
    { key: 'offer', label: 'Offer', stages: ['offer'], win_pct: 90, seats: 0, count: 0, avg_days_in_stage: null, ...empty },
  ],
  total: { seats: 8, ...empty, weekly_gp: 800, weighted_weekly_gp: 80 },
};

const mount = (period?: string) => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <MemoryRouter><RampPipelineBlock period={period} /></MemoryRouter>
  </QueryClientProvider>,
);

beforeEach(() => { rampPipeline.mockReset(); rampPipelineRoles.mockReset(); });

/** The table sits behind Show details; open it. */
const openDetails = async () => {
  fireEvent.click(await screen.findByTestId('pipeline-details-toggle'));
  return screen.findByTestId('pipeline-row-leads');
};

describe('RampPipelineBlock', () => {
  it('renders the open-leads row, the total and the policy footnote', async () => {
    rampPipeline.mockResolvedValue(DATA);
    mount();
    const leads = within(await openDetails());
    expect(leads.getByText('Open leads (estimates)')).toBeInTheDocument();
    expect(leads.queryByText('10%')).toBeNull();
    expect(leads.getByText('$800 → $80')).toBeInTheDocument();
    const total = within(screen.getByTestId('pipeline-total'));
    expect(total.getByText('Total active pipeline')).toBeInTheDocument();
    expect(total.getByText('8')).toBeInTheDocument();
    // 2026-12-11 (Srikanth): no explanatory paragraphs on the board.
    for (const gone of [/set by your org/, /Click a bar/, /Bar = open positions/, /A week is measured/, /no close dates/]) {
      expect(screen.queryByText(gone)).toBeNull();
    }
    expect(rampPipeline).toHaveBeenCalledWith(null, 'week');
  });

  it('says "Positions", has no Win % column, and puts "total → projected" under every money column', async () => {
    rampPipeline.mockResolvedValue(DATA);
    mount();
    await openDetails();
    const head = screen.getByTestId('ramp-pipeline').querySelector('thead') as HTMLElement;
    expect(within(head).getByText('Positions')).toBeInTheDocument();
    expect(within(head).queryByText(/seats/i)).toBeNull();
    expect(within(head).getAllByText('total → projected')).toHaveLength(3);
    expect(within(head).queryByText(/win %/i)).toBeNull();
  });

  it('links the leads count to the leads, and an opportunity count to its roles', async () => {
    rampPipeline.mockResolvedValue(DATA);
    rampPipelineRoles.mockResolvedValue(ROLES);
    mount();
    await openDetails();
    expect(screen.getByTestId('pipeline-positions-leads')).toHaveAttribute('href', '/leads?status=open');
    // An opportunity row is not a link to whole opportunities any more.
    expect(screen.getByTestId('pipeline-positions-released')).not.toHaveAttribute('href');
    fireEvent.click(screen.getByTestId('pipeline-positions-interviews'));
    await waitFor(() => expect(rampPipelineRoles).toHaveBeenCalledWith(expect.objectContaining({ stage: 'interviews' })));
  });

  it('carries the type and an AE’s own scope into the link', () => {
    const d = { ...DATA, staffing_type: 'full_time', owner_user_id: 'u9', scope: 'self' as const };
    expect(positionsHref(DATA.rows[0], d)).toBe('/leads?type=full_time&owner=u9&status=open');
    expect(positionsHref(DATA.rows[3], d)).toBe('/requirements?type=full_time&owner=u9&stage=offer');
  });

  it('shows only the money column the chosen type can hold', async () => {
    rampPipeline.mockResolvedValue(DATA);
    mount();
    await openDetails();
    const money = () => [...screen.getByTestId('ramp-pipeline').querySelectorAll('thead th')]
      .map((th) => th.textContent ?? '').filter((h) => h.includes('total → projected'));
    expect(money()).toHaveLength(3);
    const pick = (name: string) => fireEvent.click(within(screen.getByTestId('pipeline-type')).getByRole('button', { name }));
    pick('Enterprise');
    await waitFor(() => expect(money()).toHaveLength(1));
    expect(money()[0]).toContain('Weekly GP (Enterprise)');
    pick('Full-Time');
    await waitFor(() => expect(money()[0]).toContain('Hiring fees'));
    expect(money()).toHaveLength(1);
    pick('SOW');
    await waitFor(() => expect(money()[0]).toContain('SOW profit'));
    expect(money()).toHaveLength(1);
    // The total row lines up with the header.
    expect(screen.getByTestId('pipeline-total').querySelectorAll('td')).toHaveLength(4);
    // …and so do the target cards: one per kind of money the type can hold.
    expect(screen.getByTestId('pipeline-target-sow_profit')).toBeInTheDocument();
    expect(screen.queryByTestId('pipeline-target-weekly_gp')).toBeNull();
    expect(screen.queryByTestId('pipeline-target-hiring_fees')).toBeNull();
  });

  it('re-requests when a type chip is picked', async () => {
    rampPipeline.mockResolvedValue(DATA);
    mount();
    await screen.findByTestId('pipeline-funnel-leads');
    fireEvent.click(within(screen.getByTestId('pipeline-type')).getByRole('button', { name: 'Full-Time' }));
    await waitFor(() => expect(rampPipeline).toHaveBeenLastCalledWith('full_time', 'week'));
  });

  it('keeps the table behind Show details, and Hide details closes it', async () => {
    rampPipeline.mockResolvedValue(DATA);
    mount();
    const toggle = await screen.findByTestId('pipeline-details-toggle');
    expect(screen.getByTestId('pipeline-funnel')).toBeInTheDocument();
    expect(screen.queryByTestId('pipeline-details')).toBeNull();
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect(toggle).toHaveTextContent('Show details');
    fireEvent.click(toggle);
    expect(screen.getByTestId('pipeline-details')).toBeInTheDocument();
    expect(toggle).toHaveAttribute('aria-expanded', 'true');
    expect(toggle).toHaveTextContent('Hide details');
    fireEvent.click(toggle);
    expect(screen.queryByTestId('pipeline-details')).toBeNull();
  });

  it('has no period control of its own - the page Period drives it (2026-12-14)', async () => {
    rampPipeline.mockResolvedValue({ ...DATA, period: 'month' });
    mount('month');
    await screen.findByTestId('pipeline-funnel-leads');
    expect(screen.queryByTestId('pipeline-period')).toBeNull();
    expect(rampPipeline).toHaveBeenLastCalledWith(null, 'month');
    expect(await screen.findByTestId('pipeline-target-weekly_gp')).toHaveTextContent('this month');
    expect(screen.getByTestId('pipeline-funnel-caption')).toHaveTextContent('Open now');
  });

  it('asks for the quarter when the page is on This quarter', async () => {
    rampPipeline.mockResolvedValue({ ...DATA, period: 'quarter' });
    mount('quarter');
    await screen.findByTestId('pipeline-funnel-leads');
    expect(rampPipeline).toHaveBeenLastCalledWith(null, 'quarter');
  });

  it('This year / All time: no target cards (no target exists), the funnel still shows', async () => {
    rampPipeline.mockResolvedValue({ ...DATA, period: 'quarter' });
    mount('all');
    await screen.findByTestId('pipeline-funnel-leads');
    expect(screen.queryByTestId('pipeline-targets')).toBeNull();
    expect(screen.getByTestId('pipeline-no-target-period')).toHaveTextContent('Targets are set per week, month and quarter');
  });

  it('prints each target card from the server: gap, covered, or no target', async () => {
    rampPipeline.mockResolvedValue(DATA);
    mount();
    const gp = await screen.findByTestId('pipeline-target-weekly_gp');
    expect(gp).toHaveTextContent('$280');
    expect(gp).toHaveTextContent('of $1,000 target');
    expect(screen.getByTestId('pipeline-target-weekly_gp-text')).toHaveTextContent('Won $200 · $80 projected · gap $720 (28%)');
    expect(screen.getByTestId('pipeline-target-sow_profit-text')).toHaveTextContent('target met (150%)');
    expect(screen.getByTestId('pipeline-target-hiring_fees-text')).toHaveTextContent('no target');
    expect(screen.getByTestId('pipeline-target-hiring_fees-text')).not.toHaveTextContent('Settings');
    expect(screen.getByTestId('pipeline-period-text').textContent).toMatch(/^Since /);
  });

  it('measures a week by won alone and shows projected beside it, not in it', async () => {
    const week = {
      ...DATA,
      targets: [{ ...DATA.targets[0], counts_projected: false, covered: 200, gap: 800, pct: 20 }],
    };
    rampPipeline.mockResolvedValue(week);
    mount();
    const text = await screen.findByTestId('pipeline-target-weekly_gp-text');
    expect(text).toHaveTextContent('Won $200 · $80 projected · gap $800 (20%)');
    expect(text).not.toHaveTextContent('in the open pipeline');
    expect(screen.getByTestId('pipeline-target-weekly_gp')).toHaveTextContent('$200 of $1,000 target');
  });

  it('draws a funnel bar per stage that opens the rows it counts, labelled with projected money', async () => {
    rampPipeline.mockResolvedValue(DATA);
    mount();
    const bar = await screen.findByTestId('pipeline-funnel-leads');
    expect(bar).toHaveAttribute('href', '/leads?status=open');
    expect(bar).toHaveTextContent('4');
    expect(screen.getByTestId('pipeline-funnel-released')).not.toHaveAttribute('href');
    expect(screen.getByTestId('pipeline-funnel-leads-money')).toHaveTextContent('GP $80/wk');
    // The widest bar is the stage with the most positions.
    const width = (k: string) => (screen.getByTestId(`pipeline-funnel-${k}`).firstElementChild as HTMLElement).style.width;
    expect(width('leads')).toBe('100%');
    expect(width('released')).toBe('75%');
  });

  it('says what each bar counts in the words of the rows its click opens', async () => {
    rampPipeline.mockResolvedValue(DATA);
    mount();
    // 2 leads hold 4 estimated positions - the bar is 4, the list it opens is 2.
    expect(await screen.findByTestId('pipeline-funnel-leads-count')).toHaveTextContent('2 leads · 4 est. positions');
    expect(screen.getByTestId('pipeline-funnel-released-count')).toHaveTextContent('1 req · 3 positions');
    expect(screen.getByTestId('pipeline-funnel-offer-count')).toHaveTextContent('0 reqs · 0 positions');
  });

  it('opens the roles at an opportunity stage, and their rows add up to the bar', async () => {
    rampPipeline.mockResolvedValue(DATA);
    rampPipelineRoles.mockResolvedValue(ROLES);
    mount();
    fireEvent.click(await screen.findByTestId('pipeline-funnel-released'));
    await waitFor(() => expect(rampPipelineRoles).toHaveBeenCalledWith(
      expect.objectContaining({ stage: 'released', staffing_type: null, page: 1 }),
    ));
    const sheet = await screen.findByTestId('pipeline-roles-sheet');
    expect(within(sheet).getByTestId('pipeline-roles-totals')).toHaveTextContent('2 reqs · 3 open positions');
    const row = within(sheet).getByTestId('pipeline-role-r1');
    expect(row).toHaveTextContent('Backend Engineer');
    expect(row).toHaveTextContent('2 of 2');
    expect(row).toHaveTextContent('$1,000/wk');
    // Each row's money is in its own type's unit; the total row is the bar.
    expect(within(sheet).getByTestId('pipeline-role-r2')).toHaveTextContent('$15.3K fees');
    expect(within(sheet).getByTestId('pipeline-roles-total-row')).toHaveTextContent('3');
    expect(within(row).getByRole('link', { name: 'Platform team' })).toHaveAttribute('href', '/requirements?requirement_id=q1');
  });
});
