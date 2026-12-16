/**
 * The Requirement detail page's layout.
 *
 * Every role has its own card — title, type, seat counts, dates, skills, team
 * and its Edit role / Team / Delete role buttons — a requirement's only role
 * included (owner decision 2026-12-08: the roles stay separate from the
 * engagement's top card).
 *
 * There is no Submittals & client interviews section — every step is logged
 * and read on its position in the Positions table (owner decision 2026-12-08).
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';

const { getRequirement } = vi.hoisted(() => ({ getRequirement: vi.fn() }));
vi.mock('@/lib/api/endpoints', async (importOriginal) => {
  const actual = await importOriginal<Record<string, unknown>>();
  // Every other call on these objects resolves to an empty answer: the test
  // is about layout, not about the lists around it.
  const stub = (overrides: Record<string, unknown>) =>
    new Proxy(overrides, {
      get: (t, k: string) => (k in t ? t[k] : vi.fn().mockResolvedValue({ items: [], total: 0 })),
    });
  return {
    ...actual,
    Staffing: stub({ getRequirement: (...a: unknown[]) => getRequirement(...a) }),
    StaffingScreens: stub({ timeline: vi.fn().mockResolvedValue([]) }),
  };
});
// The signed-in user; a test may switch the role (reset in beforeEach).
const authUser = { id: 'owner-1', role: 'account_manager' };
vi.mock('@/contexts/AuthContext', () => ({
  useAuth: () => ({ user: authUser }),
}));

import Requirements from './Requirements';

const role = (over: Record<string, unknown>) => ({
  id: 'role-1', seq: 1, title: 'Contractor program 2027', staffing_type: 'enterprise_account',
  stage: 'interviewing', status: 'open', closed_at: null, start_date: '2027-01-04', duration_months: 12,
  skills: 'Java, .NET, QA', work_mode: 'hybrid', location: 'Chicago, IL', description: null,
  positions: { total: 10, open: 7, won: 3, lost: 0 }, position_ids: [],
  bill_rate: 80, pay_rate: 62, vms_fee_pct: 3, salary: null, fee_pct: null, project_value: null, project_cost: null,
  has_rates: true, profit_per_hour: 15.6, margin: 0.2, monthly_billing_won: null, monthly_profit_won: 7488,
  monthly_profit_open: 17472, hiring_fee: null, hiring_fees_won: null, hiring_fees_open: null, project_profit: null,
  assignees: [], handoff_on: null, profit_per_week: 624,
  events: { submittals: 3, interviews: 1, interviews_scheduled: 0, last_submittal_on: '2026-11-25', last_interview_on: '2026-12-01' },
  ...over,
});

const SEATS = [
  { id: 'pos-1', seq: 1, role_id: 'role-1', outcome: 'open', outcome_reason: null, decided_by_name: null, decided_at: null,
    progress: { kind: 'interview_completed', interview_round: 'second', label: 'Second round interview completed', occurred_on: '2026-12-08' } },
  { id: 'pos-2', seq: 2, role_id: 'role-1', outcome: 'open', outcome_reason: null, decided_by_name: null, decided_at: null, progress: null },
  { id: 'pos-3', seq: 3, role_id: 'role-1', outcome: 'won', outcome_reason: null, decided_by_name: 'David Lee', decided_at: '2026-11-06', progress: null },
  { id: 'pos-4', seq: 4, role_id: 'role-1', outcome: 'lost', outcome_reason: null, decided_by_name: 'David Lee', decided_at: '2026-12-08',
    progress: { kind: 'interview_completed', interview_round: 'first', label: 'First round interview completed', occurred_on: '2026-12-05' } },
];

const requirement = (roles: unknown[], positions: unknown[] = []) => ({
  id: 'req-1', short_id: 'REQ-0001', title: 'Contractor program 2027', staffing_type: 'enterprise_account',
  staffing_type_label: 'Enterprise Account', status: 'open', stage: 'interviewing', stage_label: 'Interviewing',
  next_stage: 'offer', account_id: 'a1', account_name: 'Woodgrove Bank', lead_id: null, lead_subject: null,
  hiring_manager_contact_id: 'c1', hiring_manager_name: 'Tom Reed', owner_user_id: 'owner-1', owner_name: 'David Lee',
  location: null, work_mode: null, skills: null, description: null,
  positions_total: 10, positions_open: 7, positions_won: 3, positions_lost: 0, fill_rate: null,
  start_date: '2027-01-04', duration_months: 12, created_at: '2026-11-01', updated_at: '2026-12-01', closed_at: null,
  bill_rate: 80, pay_rate: 62, vms_fee_pct: 3, salary: null, fee_pct: null, project_value: null, project_cost: null,
  has_rates: true, profit_per_hour: 15.6, margin: 0.2, monthly_billing_won: null, monthly_profit_won: 7488,
  monthly_profit_open: 17472, hiring_fee: null, hiring_fees_won: null, hiring_fees_open: null, project_profit: null,
  positions, history: [], roles,
  role_events: [
    { id: 'e1', role_id: 'role-1', kind: 'interview_completed', kind_label: 'Interview completed', occurred_on: '2026-12-01',
      candidates: 2, interview_round: 'final', interview_round_label: 'Final', note: null, logged_by_user_id: 'u1',
      logged_by_name: 'Arjun Kumar', created_at: '2026-12-01' },
    { id: 'e2', role_id: 'role-1', kind: 'submittal', kind_label: 'Submittals sent', occurred_on: '2026-11-25',
      candidates: 3, interview_round: null, interview_round_label: null, note: null, logged_by_user_id: 'u1',
      logged_by_name: 'Arjun Kumar', created_at: '2026-11-25' },
  ],
});

const mount = (url = '/requirements?requirement_id=req-1') => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <MemoryRouter initialEntries={[url]}><Requirements /></MemoryRouter>
  </QueryClientProvider>,
);

beforeEach(() => { getRequirement.mockReset(); authUser.role = 'account_manager'; authUser.id = 'owner-1'; });

describe('Requirement detail layout', { timeout: 15000 }, () => {
  it('gives a single role its own card with its details and actions', async () => {
    getRequirement.mockResolvedValue(requirement([role({})]));
    mount();
    const card = within(await screen.findByTestId('role-1'));
    expect(card.getByText('Contractor program 2027 — 10 positions')).toBeInTheDocument();
    expect(card.getByText('Enterprise Account')).toBeInTheDocument();
    expect(card.getByText('3 won')).toBeInTheDocument();
    expect(card.getByText('Chicago, IL')).toBeInTheDocument();
    expect(card.getByText('Java')).toBeInTheDocument();
    expect(card.getByTestId('role-team-1')).toHaveTextContent('Not handed to recruiting yet');
    expect(card.getByRole('button', { name: /Edit requirement/ })).toBeInTheDocument();
    expect(card.getByRole('button', { name: /Team/ })).toBeInTheDocument();
    expect(card.getByRole('button', { name: /Delete requirement/ })).toBeInTheDocument();
  });

  it('keeps one card per role when there are several', async () => {
    getRequirement.mockResolvedValue(requirement([
      role({}),
      role({ id: 'role-2', seq: 2, title: 'QA Engineer', positions: { total: 2, open: 2, won: 0, lost: 0 } }),
    ]));
    mount();
    expect(await screen.findByText('QA Engineer — 2 positions')).toBeInTheDocument();
    expect(screen.getByText('Contractor program 2027 — 10 positions')).toBeInTheDocument();
  });

  it('numbers each role\u2019s positions from 1', async () => {
    const qa = [
      { id: 'pos-11', seq: 11, number: 1, role_id: 'role-2', outcome: 'open', outcome_reason: null, decided_by_name: null, decided_at: null, progress: null },
      { id: 'pos-12', seq: 12, number: 2, role_id: 'role-2', outcome: 'open', outcome_reason: null, decided_by_name: null, decided_at: null, progress: null },
    ];
    getRequirement.mockResolvedValue(requirement([
      role({ position_ids: ['pos-1'] }),
      role({ id: 'role-2', seq: 2, title: 'QA Engineer', position_ids: ['pos-11', 'pos-12'], positions: { total: 2, open: 2, won: 0, lost: 0 } }),
    ], [...SEATS.slice(0, 1), ...qa] as never));
    mount();
    const row = await screen.findByTestId('position-row-11');
    expect(row.querySelectorAll('td')[1]).toHaveTextContent(/^1$/);
    expect(screen.getByTestId('position-row-12').querySelectorAll('td')[1]).toHaveTextContent(/^2$/);
    expect(screen.queryByText(/^11$/)).toBeNull();
  });

  it('has no role-level Submittals & client interviews section', async () => {
    getRequirement.mockResolvedValue(requirement([role({})]));
    mount();
    await screen.findByTestId('role-1');
    expect(screen.queryByTestId('role-events-1')).toBeNull();
    expect(screen.queryByText(/Submittals & client interviews/)).toBeNull();
    expect(screen.queryByRole('button', { name: /Log submittal/ })).toBeNull();
  });

  it('shows each position’s status, its history and an update icon', async () => {
    const withSeats = requirement([role({ position_ids: ['pos-1', 'pos-2', 'pos-3', 'pos-4'] })], SEATS);
    withSeats.role_events = [
      { id: 'e3', role_id: 'role-1', position_id: 'pos-1', kind: 'interview_completed', kind_label: 'Interview completed',
        progress_label: 'Second round interview completed', occurred_on: '2026-12-08', candidates: 1, interview_round: 'second',
        interview_round_label: 'Second', note: null, logged_by_user_id: 'u1', logged_by_name: 'Arjun Kumar', created_at: '2026-12-08T16:02:00Z' },
      { id: 'e4', role_id: 'role-1', position_id: 'pos-1', kind: 'interview_completed', kind_label: 'Interview completed',
        progress_label: 'First round interview completed', occurred_on: '2026-12-05', candidates: 1, interview_round: 'first',
        interview_round_label: 'First', note: null, logged_by_user_id: 'u1', logged_by_name: 'Arjun Kumar', created_at: '2026-12-05' },
    ] as never;
    getRequirement.mockResolvedValue(withSeats);
    mount();
    const board = await screen.findByTestId('positions-board-1');
    const heads = [...board.querySelectorAll('thead th')].map((th) => th.textContent).filter(Boolean);
    expect(heads).toEqual(['#', 'Interview status', 'Closed on', 'Start → end', 'Note', 'Outcome']);
    expect(screen.getByTestId('position-status-1')).toHaveTextContent('Second round interview completed');
    expect(screen.getByTestId('position-status-2')).toHaveTextContent('Not started');
    // A decided seat names its result instead of "Not started".
    expect(screen.getByTestId('position-status-3')).toHaveTextContent('No interview steps logged - Won');
    expect(screen.getByTestId('position-status-4')).toHaveTextContent('First round interview completed - Lost');
    // The arrow opens the full story, oldest first.
    fireEvent.click(screen.getByTestId('position-history-toggle-1'));
    const steps = [...screen.getByTestId('position-history-1').querySelectorAll('li')].map((li) => li.textContent ?? '');
    expect(steps[0]).toContain('First round interview completed');
    expect(steps[1]).toContain('Second round interview completed');
    // ...each with the moment it was entered (2026-12-10).
    expect(steps[1]).toMatch(/logged Dec 8, 2026, \d{1,2}:\d{2} [AP]M/);
    // An interview step is the seat itself — no head count on it.
    expect(steps.join(' ')).not.toContain('candidate');
    // The icon opens the status popup with the position filled in.
    fireEvent.click(screen.getByTestId('position-update-2'));
    expect(await screen.findByTestId('role-event-position')).toHaveValue('Position 2');
  });

  it('turns the role stage amber when its open positions are not all there', async () => {
    // Role at Interviewing: position 1 is interviewing, position 2 has nothing yet.
    getRequirement.mockResolvedValue(requirement([role({ position_ids: ['pos-1', 'pos-2'] })], SEATS.slice(0, 2)));
    mount();
    const current = await screen.findByTestId('role-stage-current-1');
    expect(current).toHaveAttribute('data-uneven', 'true');
    expect(screen.getByTestId('role-stage-count-1-sourcing')).toHaveTextContent('1 position');
    expect(screen.getByTestId('role-stage-count-1-interviewing')).toHaveTextContent('1 position');
    expect(screen.getByTestId('role-stage-uneven-1'))
      .toHaveTextContent('Not every open position is at Interviewing yet: 1 sourcing · 1 interviewing.');
  });

  it('turns every stage still holding SOME of the open positions amber, not a tick (2026-12-10)', async () => {
    // Role at Interviewing: position 1 is interviewing, position 2 still sourcing.
    getRequirement.mockResolvedValue(requirement([role({ position_ids: ['pos-1', 'pos-2'] })], SEATS.slice(0, 2)));
    mount();
    await screen.findByTestId('role-stage-current-1');
    const sourcing = screen.getByTestId('role-stage-step-1-sourcing');
    expect(sourcing).toHaveAttribute('data-uneven', 'true');
    expect(sourcing).not.toHaveAttribute('data-done');
    // A stage BETWEEN the furthest-behind position and the role's stage holds
    // no position, but one position has not been through it: amber, not a tick.
    const submitted = screen.getByTestId('role-stage-step-1-submitted');
    expect(submitted).toHaveAttribute('data-uneven', 'true');
    expect(submitted).not.toHaveAttribute('data-done');
    // A passed stage holding no position keeps its tick.
    expect(screen.getByTestId('role-stage-step-1-open')).toHaveAttribute('data-done', 'true');
  });

  it('keeps the stage plain when every open position is there', async () => {
    getRequirement.mockResolvedValue(requirement([role({ position_ids: ['pos-1'] })], SEATS.slice(0, 1)));
    mount();
    const current = await screen.findByTestId('role-stage-current-1');
    expect(current).not.toHaveAttribute('data-uneven');
    expect(screen.queryByTestId('role-stage-uneven-1')).toBeNull();
  });

  it('has no "Move to" button and a read-only tracker - positions move the stage (2026-12-10)', async () => {
    getRequirement.mockResolvedValue(requirement([role({ position_ids: ['pos-1'] })], SEATS.slice(0, 1)));
    mount();
    const tracker = await screen.findByTestId('role-stage-1');
    expect(screen.queryByRole('button', { name: /Move to/ })).toBeNull();
    expect(tracker.querySelector('button')).toBeNull();
    // Update status sits in the Outcome cell beside Won / Lost.
    const update = screen.getByTestId('position-update-1');
    const cell = update.closest('td') as HTMLElement;
    expect(cell).toHaveTextContent('Won');
  });

  it('names each stage with an icon, never a step number (2026-12-09)', async () => {
    getRequirement.mockResolvedValue(requirement([role({ position_ids: ['pos-1'] })], SEATS.slice(0, 1)));
    mount();
    const current = await screen.findByTestId('role-stage-current-1');
    const tracker = screen.getByTestId('role-stage-1');
    // "4" on Interviewing read as "4 positions interviewing": no circle holds a digit.
    const circles = [current, ...tracker.querySelectorAll('[data-testid^="role-stage-step-1-"]')];
    expect(circles).toHaveLength(6);
    for (const c of circles) {
      expect(c.textContent ?? '').not.toMatch(/d/);
      expect(c.querySelector('svg')).not.toBeNull();
    }
    // Done steps are ticked; the stage names stay as text under the circles.
    expect(screen.getByTestId('role-stage-step-1-open')).toHaveAttribute('data-done', 'true');
    expect(screen.getByTestId('role-stage-step-1-offer')).not.toHaveAttribute('data-done');
    expect(tracker).toHaveTextContent('Interviewing');
  });
});

/** "Needs your attention" alerts open the exact item, outlined (2026-12-11). */
describe('Opened from an alert', { timeout: 15000 }, () => {
  const inDays = (n: number) => {
    const d = new Date(); d.setDate(d.getDate() + n);
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
  };
  const withEnding = () => requirement([role({ position_ids: ['pos-1', 'pos-2', 'pos-3', 'pos-4'] })],
    SEATS.map((p) => (p.id === 'pos-3' ? { ...p, start_date: '2026-10-21', end_date: inDays(10) } : p)));
  const url = (q: string) => `/requirements?requirement_id=req-1&${q}`;

  it('roll-off: outlines the ENDING position with "Ends in N days", nothing else', async () => {
    getRequirement.mockResolvedValue(withEnding());
    mount(url('focus=rolloff&role=role-1&positions=pos-3&days=10'));
    const row = await screen.findByTestId('position-row-3');
    expect(row).toHaveAttribute('data-alert-focus', 'true');
    expect(screen.getByTestId('position-alert-chip-3')).toHaveTextContent('Ends in 10 days');
    expect(screen.getByTestId('position-row-1')).not.toHaveAttribute('data-alert-focus');
    expect(screen.getByTestId('role-1')).not.toHaveAttribute('data-alert-focus');
  });

  it('feedback stall: outlines the interviewed position with "Waiting N days for feedback"', async () => {
    getRequirement.mockResolvedValue(withEnding());
    mount(url('focus=feedback_stall&role=role-1&positions=pos-1&days=8'));
    expect(await screen.findByTestId('position-row-1')).toHaveAttribute('data-alert-focus', 'true');
    expect(screen.getByTestId('position-alert-chip-1')).toHaveTextContent('Waiting 8 days for feedback');
    expect(screen.getByTestId('position-row-2')).not.toHaveAttribute('data-alert-focus');
  });

  it('role aging: outlines the ROLE with "No submittals in N days"', async () => {
    getRequirement.mockResolvedValue(withEnding());
    mount(url('focus=role_aging&role=role-1&days=12'));
    expect(await screen.findByTestId('role-1')).toHaveAttribute('data-alert-focus', 'true');
    expect(screen.getByTestId('role-alert-chip-1')).toHaveTextContent('No submittals in 12 days');
  });

  it('the outline clears on the next click, and an ordinary visit outlines nothing', async () => {
    getRequirement.mockResolvedValue(withEnding());
    const { unmount } = mount(url('focus=rolloff&role=role-1&positions=pos-3&days=10'));
    const row = await screen.findByTestId('position-row-3');
    await new Promise((r) => setTimeout(r, 450));
    fireEvent.mouseDown(document.body);
    await waitFor(() => expect(row).not.toHaveAttribute('data-alert-focus'));
    unmount();
    mount();
    await screen.findByTestId('position-row-3');
    expect(document.querySelector('[data-alert-focus="true"]')).toBeNull();
  });
});

/** Account / hiring manager / lead names link only when the viewer may open
 *  that page - a recruiter cannot, so they read as plain names (2026-12-11). */
describe('Record names on the opportunity', { timeout: 15000 }, () => {
  const withLead = () => ({ ...requirement([role({})]), lead_id: 'lead-1', lead_subject: 'Contractor program lead' });

  it('are links for an Account Executive', async () => {
    getRequirement.mockResolvedValue(withLead());
    mount();
    expect(await screen.findByRole('link', { name: 'Woodgrove Bank' })).toHaveAttribute('href', '/accounts?account_id=a1');
    expect(screen.getByRole('link', { name: 'Tom Reed' })).toHaveAttribute('href', '/contacts?contact_id=c1');
    expect(screen.getByRole('link', { name: 'Contractor program lead' })).toHaveAttribute('href', '/leads?lead_id=lead-1');
  });

  it('are plain text for a recruiter', async () => {
    authUser.role = 'recruiter';
    authUser.id = 'rec-1';
    getRequirement.mockResolvedValue(withLead());
    mount();
    expect(await screen.findByText('Woodgrove Bank')).toBeInTheDocument();
    for (const name of ['Woodgrove Bank', 'Tom Reed', 'Contractor program lead']) {
      expect(screen.queryByRole('link', { name })).toBeNull();
      expect(screen.getByText(name)).toHaveAttribute('data-testid', 'record-name-plain');
    }
  });
});
