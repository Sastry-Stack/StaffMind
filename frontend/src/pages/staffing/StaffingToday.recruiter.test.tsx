/**
 * A recruiter's Today is "Your work" and the leaderboard (2026-12-10).
 *
 * Srikanth: "they will just see the positions assigned to them, and a
 * leaderboard." The server now sends a recruiter the leaderboard ONLY - every
 * company section comes back null (`recruiter_view`). The page must render
 * that without reading a section that is not there, without the money each
 * owner earned, and without the company-snapshot Export.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

const dashboard = vi.fn();
const layout = vi.fn();
vi.mock('@/lib/api/endpoints', () => ({
  StaffingScreens: {
    dashboard: (...a: unknown[]) => dashboard(...a),
    myWork: () => Promise.resolve({
      assigned_roles: [
        { requirement_id: 'q1', short_id: 'REQ-1', requirement_title: 'Data platform', account_name: 'Acme',
          role_id: 'ro1', role_title: 'Data Engineer', stage: 'sourcing', status: 'open', open_seats: 2 },
        { requirement_id: 'q2', short_id: 'REQ-2', requirement_title: 'QA', account_name: 'Acme',
          role_id: 'ro2', role_title: 'QA Engineer', stage: 'interviewing', status: 'open', open_seats: 1 },
      ],
      open_seats_assigned: 3, owned_open_requirements: 0, honest_gaps: [],
    }),
  },
  Today: { layout: () => layout() },
}));
vi.mock('@/lib/useOrgSettings', () => ({ useResearchEnabled: () => false }));
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

import StaffingToday from './StaffingToday';

const RECRUITER_DASHBOARD = {
  period: 'quarter', since: '2026-10-01T00:00:00Z', recruiter_view: true,
  cards: null, requirements_by_type: null, leads_by_status: null, positions: null, money: null,
  top_starts: [], top_accounts_open: [],
  top_positions_won_by: 'recruiter',
  top_positions_won: [
    { rank: 1, user_id: 'r2', name: 'David Lee', count: 3, count_prior: 1, delta: 2, is_you: false },
    { rank: 2, user_id: 'r1', name: 'Priya Raman', count: 1, count_prior: 1, delta: 0, is_you: true },
  ],
};

beforeEach(() => {
  dashboard.mockReset().mockResolvedValue(RECRUITER_DASHBOARD);
  layout.mockReset().mockResolvedValue({
    widgets: [{ key: 'my_work', visible: true, span: 'full' }, { key: 'top_positions_won', visible: true, span: 'full' }],
  });
});

describe('Staffing Today - recruiter', () => {
  it('shows their work and the leaderboard, nothing of the company, no Export', async () => {
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter><StaffingToday /></MemoryRouter>
      </QueryClientProvider>,
    );
    const board = await screen.findByTestId('today-board');
    await waitFor(() => expect(board.querySelectorAll('[data-block]').length).toBe(2));
    expect([...board.querySelectorAll('[data-block]')].map((b) => b.getAttribute('data-block')))
      .toEqual(['my_work', 'top_positions_won']);
    // The RECRUITERS ranked (2026-12-10), the viewer's own row marked.
    expect(screen.getByText('Top recruiters by positions won')).toBeInTheDocument();
    expect(screen.getByRole('columnheader', { name: 'Recruiter' })).toBeInTheDocument();
    expect(screen.getByText('David Lee')).toBeInTheDocument();
    const mine = board.querySelector('tr[data-you="true"]');
    expect(mine?.textContent).toContain('Priya Raman');
    expect(mine?.textContent).toContain('(you)');
    expect(screen.queryByRole('columnheader', { name: /Profit/ })).toBeNull();
    expect(screen.queryByTestId('today-cards')).toBeNull();
    expect(screen.queryByTestId('today-money')).toBeNull();
    expect(screen.queryByTestId('today-export')).toBeNull();
    expect(screen.getByText('Your work and the leaderboard')).toBeInTheDocument();
  });

  it('shows each role’s STAGE in Your work - never "Closed" for an open role', async () => {
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter><StaffingToday /></MemoryRouter>
      </QueryClientProvider>,
    );
    const engineer = (await screen.findByText('Data Engineer')).closest('tr')!;
    expect(engineer).toHaveTextContent('Sourcing');
    expect(screen.getByText('QA Engineer').closest('tr')!).toHaveTextContent('Interviewing');
    const block = engineer.closest('[data-block]')!;
    expect(block.textContent).not.toContain('Closed');
  });
});
