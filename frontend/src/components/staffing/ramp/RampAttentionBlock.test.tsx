/**
 * Needs your attention. Money at stake is printed in the unit the server
 * named (never recomputed), each item links to its opportunity, and an
 * answered request with no items says so — distinct from a failed one.
 *
 * Shaped by who is looking (2026-12-08 demo): an Account Executive gets their
 * own list; a Head of Operations gets a snapshot (count tiles + alerts per
 * person) and clicks into the list, filtered — never a long list first.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import type { StaffingAttention, StaffingAttentionItem } from '@/lib/api/endpoints';

const rampAttention = vi.fn();
vi.mock('@/lib/api/endpoints', () => ({
  Staffing: { rampAttention: (team?: string) => rampAttention(team) },
}));

import { byPerson, KINDS, RampAttentionBlock } from './RampAttentionBlock';
import { stakeLabel } from './rampShared';

const item = (over: Partial<StaffingAttentionItem>): StaffingAttentionItem => ({
  kind: 'role_aging', label: 'Req aging', severity: 'high', detail: 'no submittal in 9 days', days: 9,
  money: { amount: 600, unit: 'week' }, step: 'Ask the recruiters for two profiles this week.',
  owner_user_id: 'u1', owner_name: 'Dana Brooks', owner_cohort: '31–60 days',
  requirement_id: 'req-1', requirement_short_id: 'REQ-0001', role_id: 'r1', role_title: 'Java Developer',
  staffing_type: 'tm_consulting', staffing_type_short: 'T&M', account_id: 'a1', account_name: 'AT&T',
  ...over,
});

const LIMITS = { role_aging_days: 7, feedback_stall_days: 5, rolloff_days: 30 };

const mount = () => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <MemoryRouter><RampAttentionBlock /></MemoryRouter>
  </QueryClientProvider>,
);

beforeEach(() => { rampAttention.mockReset(); });

describe('RampAttentionBlock', () => {
  it('renders items with money by unit and a link to the requirement', async () => {
    const data: StaffingAttention = {
      scope: 'all', source: 'rule', limits: LIMITS,
      items: [
        item({}),
        item({ kind: 'feedback_stall', label: 'Feedback stalled', severity: 'medium', role_id: 'r2', money: { amount: 900, unit: 'fee' } }),
        item({ kind: 'rolloff', label: 'Roll-off soon', role_id: 'r3', money: { amount: null, unit: 'project_ends' } }),
      ],
    };
    rampAttention.mockResolvedValue(data);
    mount();
    const aging = within(await screen.findByTestId('attention-role_aging'));
    expect(aging.getByText('Req aging')).toBeInTheDocument();
    expect(aging.getByTestId('attention-stake')).toHaveTextContent('$600 / wk');
    expect(aging.getByText('Ask the recruiters for two profiles this week.')).toBeInTheDocument();
    // "What" is the link to the requirement, with its reference under it.
    const link = aging.getByTestId('attention-link');
    expect(link).toHaveTextContent('AT&T · Java Developer · T&M · no submittal in 9 days');
    // 2026-12-11: the link opens the opportunity AT the role it is about.
    expect(link).toHaveAttribute('href', '/requirements?requirement_id=req-1&focus=role_aging&role=r1&days=9');
    expect(aging.getByText('REQ-0001')).toBeInTheDocument();
    expect(within(screen.getByTestId('attention-feedback_stall')).getByTestId('attention-stake')).toHaveTextContent('$900 fee');
    expect(within(screen.getByTestId('attention-rolloff')).getByTestId('attention-stake')).toHaveTextContent('project ends');
    expect(screen.getByText('rule')).toBeInTheDocument();
  });

  it('uses the PDF headings and has no hidden extra column', async () => {
    rampAttention.mockResolvedValue({ scope: 'all', source: 'rule', limits: LIMITS, items: [item({})] });
    mount();
    await screen.findByTestId('attention-role_aging');
    const heads = [...document.querySelectorAll('[data-testid="ramp-attention"] thead th')].map((th) => th.textContent);
    expect(heads).toEqual(['Alert', 'What', 'Owner · cohort', 'Days', 'Money at stake', 'Suggested next step']);
    // A screen-reader-only label with no positioned parent once stretched the
    // whole page and made it scroll up; none may come back here.
    expect(document.querySelector('[data-testid="ramp-attention"] .sr-only')).toBeNull();
  });

  it('says so when nothing needs attention', async () => {
    rampAttention.mockResolvedValue({ scope: 'all', source: 'rule', limits: LIMITS, items: [] });
    mount();
    expect(await screen.findByText('Nothing needs your attention.')).toBeInTheDocument();
  });

  it('gives a manager a snapshot first, and the list only on a click', async () => {
    rampAttention.mockResolvedValue({
      scope: 'all', source: 'rule', limits: LIMITS, can_see_team: true, team: 'all',
      items: [
        item({}),
        item({ role_id: 'r2' }),
        item({ kind: 'feedback_stall', label: 'Feedback stall', owner_user_id: 'u2', owner_name: 'Omar Haddad', role_id: 'r3' }),
        item({ kind: 'rolloff', label: 'Upcoming end < 30 d', owner_user_id: 'u2', owner_name: 'Omar Haddad', role_id: 'r4' }),
      ],
    } as StaffingAttention);
    mount();
    // The tiles count by kind and say how many people.
    const aging = await screen.findByTestId('attention-tile-role_aging');
    expect(aging).toHaveTextContent('Req aging2');
    expect(aging).toHaveTextContent('1 person');
    expect(screen.getByTestId('attention-tile-rolloff')).toHaveTextContent('Upcoming ends1');
    // Needs attention: most alerts first, each named with its kinds.
    const people = within(screen.getByTestId('attention-people')).getAllByRole('button');
    expect(people[0]).toHaveAccessibleName(/Dana Brooks: Req aging 2/);
    // No list until asked.
    expect(screen.queryByTestId('ramp-attention')).toBeNull();
    fireEvent.click(aging);
    expect(screen.getByTestId('attention-showing')).toHaveTextContent('Showing 2 of 4 · Req aging');
    expect(screen.getAllByTestId('attention-role_aging')).toHaveLength(2);
    // A person narrows it too; clicking the tile again clears the kind.
    fireEvent.click(aging);
    fireEvent.click(screen.getByTestId('attention-person-u2'));
    expect(screen.getByTestId('attention-showing')).toHaveTextContent('Showing 2 of 4 · Omar Haddad');
    fireEvent.click(screen.getByTestId('attention-hide'));
    expect(screen.queryByTestId('ramp-attention')).toBeNull();
    fireEvent.click(screen.getByTestId('attention-show-all'));
    expect(screen.getByTestId('attention-showing')).toHaveTextContent('Showing 4 of 4');
  });

  it('asks for My team when the manager picks it', async () => {
    rampAttention.mockResolvedValue({ scope: 'all', source: 'rule', limits: LIMITS, can_see_team: true, team: 'all', items: [item({})] });
    mount();
    await screen.findByTestId('attention-snapshot');
    expect(rampAttention).toHaveBeenLastCalledWith('all');
    fireEvent.click(within(screen.getByTestId('attention-team')).getByRole('button', { name: 'My team' }));
    await waitFor(() => expect(rampAttention).toHaveBeenLastCalledWith('mine'));
  });

  it('gives an Account Executive their own list, with no team switch or chart', async () => {
    rampAttention.mockResolvedValue({ scope: 'self', source: 'rule', limits: LIMITS, can_see_team: false, team: 'self', items: [item({})] });
    mount();
    expect(await screen.findByTestId('ramp-attention')).toBeInTheDocument();
    expect(screen.queryByTestId('attention-snapshot')).toBeNull();
    expect(screen.queryByTestId('attention-team')).toBeNull();
  });

  it('groups alerts per person, most first', () => {
    const rows = byPerson([
      item({ owner_user_id: 'a', owner_name: 'Ann' }),
      item({ owner_user_id: 'b', owner_name: 'Ben' }),
      item({ owner_user_id: 'b', owner_name: 'Ben', kind: 'rolloff' }),
      item({ owner_user_id: null, owner_name: null }),
    ]);
    expect(rows.map((r) => [r.name, r.total])).toEqual([['Ben', 2], ['Ann', 1], ['Not assigned', 1]]);
    expect(rows[0].counts).toEqual({ role_aging: 1, rolloff: 1 });
  });

  it('labels each money unit', () => {
    expect(stakeLabel({ amount: 500, unit: 'project' })).toBe('$500 project');
    expect(stakeLabel({ amount: 500, unit: 'fee' })).toBe('$500 fee');
    expect(stakeLabel({ amount: 500, unit: 'week' })).toBe('$500 / wk');
    expect(stakeLabel({ amount: null, unit: 'project_ends' })).toBe('project ends');
    expect(stakeLabel(null)).toBe('—');
  });
});

describe("the alert words and order (2026-12-14, Manny's review)", () => {
  it('Upcoming ends leads, in red; then Req aging and Interview feedback - no AE gone quiet (2026-12-14)', () => {
    expect(KINDS.map((k) => k.label)).toEqual(['Upcoming ends', 'Req aging', 'Interview feedback']);
    expect(KINDS[0].kind).toBe('rolloff');
    expect(KINDS[0].swatch).toContain('#d03b3b'); // the status palette's critical red
  });
});

describe('the list rows wear their kind colour (2026-12-14)', () => {
  it('each row carries the same dot as its tile', async () => {
    rampAttention.mockResolvedValue({
      scope: 'self', source: 'rule', limits: LIMITS,
      items: [item({ kind: 'rolloff', label: 'Upcoming end < 30 d', role_id: 'r9' })],
    } as StaffingAttention);
    mount();
    const badge = await screen.findByTestId('attention-kind-rolloff');
    expect(badge).toHaveTextContent('Upcoming end < 30 d');
    expect(badge.querySelector('span')?.className).toContain('#d03b3b');
  });
});
