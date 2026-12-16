/**
 * AE ramp & recency, laid out like the client's scorecard: counts as
 * Week / MTD pairs (deals MTD / QTD), the reporting period stated once above
 * the table, the Team filter only for someone who can see a team, and the
 * misses behind "N behind" reachable as sentences under a rule pill.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import type { StaffingScorecard, StaffingScorecardRow } from '@/lib/api/endpoints';

const rampScorecard = vi.fn();
vi.mock('@/lib/api/endpoints', () => ({
  Staffing: { rampScorecard: (...a: unknown[]) => rampScorecard(...a) },
}));

import { AeScorecardBlock, reportingLine } from './AeScorecardBlock';

const c = (week: number, mtd: number, qtd: number) => ({ week, mtd, qtd });

const row = (over: Partial<StaffingScorecardRow>): StaffingScorecardRow => ({
  user_id: 'u1', name: 'Dana Brooks', hire_date: '2026-10-30', reports_to_user_id: null,
  tenure_days: 38, cohort: 'days_1_90', cohort_label: 'Days 1–90',
  counts: {
    net_new_meetings: c(4, 6, 9), meetings: c(5, 8, 12), interviews: c(1, 2, 3), deals_won: c(0, 1, 2),
  },
  net_new_meetings: 4, meetings: 5, interviews: 1,
  last_interview_on: '2026-11-25', days_since_interview: 12,
  deals_won: 0, last_deal_on: null, days_since_deal: null, days_since_net_new: 3,
  weekly_gp_run_rate: 400, hiring_fees_qtd: null,
  status: 'behind',
  misses: [
    { code: 'net_new', text: 'Needs 3 net-new meetings a week; has 2.' },
    { code: 'interview', text: 'No client interview in the last 10 days.' },
  ],
  flags: ['interview'],
  ...over,
});

const REPORTING = {
  week_start: '2026-12-07', week_end: '2026-12-13', month_start: '2026-12-01',
  quarter_start: '2026-10-01', quarter_label: 'Q4 FY2026', today: '2026-12-08',
};

const data = (over: Partial<StaffingScorecard> = {}): StaffingScorecard => ({
  reporting: REPORTING,
  period: 'week', period_start: '2026-12-07', quarter_start: '2026-10-01',
  team: 'all', staffing_type: null, can_see_team: true, source: 'rule',
  rows: [
    row({}),
    row({ user_id: 'u2', name: 'Ravi Kumar', status: 'on_track', misses: [], flags: [] }),
    row({ user_id: 'u3', name: 'Sam Lee', status: 'not_set', tenure_days: null, cohort_label: null, misses: [], flags: [] }),
  ],
  ...over,
});

const mount = (url = '/today') => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <MemoryRouter initialEntries={[url]}><AeScorecardBlock /></MemoryRouter>
  </QueryClientProvider>,
);

beforeEach(() => { rampScorecard.mockReset(); });

describe('AeScorecardBlock', () => {
  it('renders a row per AE with the status pills', async () => {
    rampScorecard.mockResolvedValue(data());
    mount();
    expect(await screen.findByText('Dana Brooks')).toBeInTheDocument();
    expect(screen.getByTestId('red-flags-u1')).toHaveTextContent('2 red flags');
    expect(screen.getByText('On track')).toBeInTheDocument();
    expect(screen.getByText('Cohort not set')).toBeInTheDocument();
    expect(within(screen.getByTestId('scorecard-row-u1')).getByText('38 days')).toBeInTheDocument();
    expect(screen.getByText('Hire date not set')).toBeInTheDocument();
    expect(rampScorecard).toHaveBeenCalledWith({ period: 'week', team: 'all', staffing_type: null });
  });

  it('shows counts as Week / MTD pairs and deals as MTD / QTD, like the client table', async () => {
    rampScorecard.mockResolvedValue(data());
    mount();
    const r = within(await screen.findByTestId('scorecard-row-u1'));
    expect(r.getByTestId('cell-net-new')).toHaveTextContent('4 / 6');
    expect(r.getByTestId('cell-meetings')).toHaveTextContent('5 / 8');
    expect(r.getByTestId('cell-interviews')).toHaveTextContent('1 / 2');
    expect(r.getByTestId('cell-deals')).toHaveTextContent('1 / 2');
    expect(screen.getAllByText('Wk / MTD')).toHaveLength(3);
    expect(screen.getByText('MTD / QTD')).toBeInTheDocument();
    // No period switch any more: the pairs carry every period at once.
    expect(screen.queryByTestId('scorecard-period')).toBeNull();
  });

  it('states the reporting period once, with the fiscal quarter', async () => {
    rampScorecard.mockResolvedValue(data());
    mount();
    const line = await screen.findByTestId('scorecard-reporting');
    expect(line).toHaveTextContent('Week of Dec 7–13, 2026');
    expect(line).toHaveTextContent('Month-to-date (MTD): Dec 2026');
    expect(line).toHaveTextContent('Quarter-to-date (QTD): Q4 FY2026 (from Oct 1)');
    expect(reportingLine({ ...REPORTING, week_start: '2026-11-30', week_end: '2026-12-06' }).week)
      .toBe('Week of Nov 30 – Dec 6, 2026');
    // 2026-12-11 (Srikanth): the "how to read this" footnote is gone - the
    // column headers already say Wk / MTD.
    expect(screen.queryByText(/Each pair reads/)).toBeNull();
    expect(screen.queryByText(/Click a row to see why/)).toBeNull();
  });

  it('marks a flagged recency red and says "Pending" for no deal', async () => {
    rampScorecard.mockResolvedValue(data());
    mount();
    const r = within(await screen.findByTestId('scorecard-row-u1'));
    expect(r.getByTestId('last-interview').querySelector('.text-destructive')).not.toBeNull();
    expect(r.getByTestId('last-interview')).toHaveTextContent('(12d ago)');
    expect(r.getByTestId('last-deal')).toHaveTextContent('— (Pending)');
  });

  it('expands the misses as sentences under a rule pill', async () => {
    rampScorecard.mockResolvedValue(data());
    mount();
    expect(screen.queryByText('Needs 3 net-new meetings a week; has 2.')).toBeNull();
    fireEvent.click(await screen.findByTestId('scorecard-row-u1'));
    const misses = within(screen.getByTestId('scorecard-misses-u1'));
    expect(misses.getByText('Needs 3 net-new meetings a week; has 2.')).toBeInTheDocument();
    expect(misses.getByText('No client interview in the last 10 days.')).toBeInTheDocument();
    expect(misses.getByText('rule')).toBeInTheDocument();
  });

  it('re-requests with the type and team filters', async () => {
    rampScorecard.mockResolvedValue(data());
    mount();
    await screen.findByText('Dana Brooks');
    fireEvent.click(within(screen.getByTestId('scorecard-type')).getByRole('button', { name: 'SOW' }));
    await waitFor(() =>
      expect(rampScorecard).toHaveBeenLastCalledWith({ period: 'week', team: 'all', staffing_type: 'sow_package' }));
    fireEvent.click(within(screen.getByTestId('scorecard-team')).getByRole('button', { name: 'My team' }));
    await waitFor(() =>
      expect(rampScorecard).toHaveBeenLastCalledWith({ period: 'week', team: 'mine', staffing_type: 'sow_package' }));
  });

  it('shows only the money columns the chosen type can hold', async () => {
    rampScorecard.mockResolvedValue(data());
    mount();
    await screen.findByText('Dana Brooks');
    const heads = () => [...screen.getByTestId('ae-scorecard').querySelectorAll('thead th')].map((th) => th.textContent ?? '');
    expect(heads().some((h) => h.startsWith('Weekly GP'))).toBe(true);
    expect(heads().some((h) => h.startsWith('Hiring fees'))).toBe(true);
    const pick = (name: string) => fireEvent.click(within(screen.getByTestId('scorecard-type')).getByRole('button', { name }));
    pick('Enterprise');
    await waitFor(() => expect(heads().some((h) => h.startsWith('Hiring fees'))).toBe(false));
    expect(heads().find((h) => h.startsWith('Weekly GP'))).toContain('Enterprise');
    pick('Full-Time');
    await waitFor(() => expect(heads().some((h) => h.startsWith('Weekly GP'))).toBe(false));
    expect(heads().some((h) => h.startsWith('Hiring fees'))).toBe(true);
    pick('SOW');
    await waitFor(() => expect(heads().some((h) => h.startsWith('Hiring fees'))).toBe(false));
    expect(heads().some((h) => h.startsWith('Weekly GP'))).toBe(false);
  });

  it('hides the Team filter when the viewer can only see themselves', async () => {
    rampScorecard.mockResolvedValue(data({ can_see_team: false, team: 'self', rows: [row({})] }));
    mount();
    await screen.findByText('Dana Brooks');
    expect(screen.queryByTestId('scorecard-team')).toBeNull();
    expect(screen.getByTestId('scorecard-type')).toBeInTheDocument();
  });
});
