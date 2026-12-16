/**
 * The Activities page in Talent Solutions (2026-12-11).
 *
 * The same page serves both divisions. What it LISTS is the viewer's own
 * division - the server partitions activities and tasks
 * (tests/integration/test_activities_division_live.py). What this file pins is
 * the page's half:
 *   - in Staffing the Services-only ways to CREATE an activity are not
 *     offered: "Log a meeting" (the Services Scribe) and the page's "Log
 *     Activity" form pick Services opportunities and leads, which Staffing
 *     cannot reach; the Tasks panel runs in its Staffing mode instead (a
 *     task on a lead, opportunity, account or contact - MyTasksPanel.staffing);
 *   - an activity on a Staffing opportunity links to that opportunity;
 *   - Account Executives and the Head of Operations can open the page, a
 *     recruiter cannot.
 * Every "not offered" has its control: Services still offers all three.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

const list = vi.fn();
let staffing = true;

vi.mock('@/lib/api/endpoints', async (orig) => ({
  ...(await orig<typeof import('@/lib/api/endpoints')>()),
  Activities: { list: (...a: unknown[]) => list(...a) },
}));
vi.mock('@/lib/division', async (orig) => ({
  ...(await orig<typeof import('@/lib/division')>()),
  useDivision: () => ({ isStaffing: staffing, division: staffing ? 'staffing' : 'services', ready: true }),
}));
vi.mock('@/components/tasks/MyTasksPanel', () => ({
  MyTasksPanel: ({ staffing = false }: { staffing?: boolean }) =>
    <div data-testid="tasks-panel" data-staffing={String(staffing)} />,
}));
vi.mock('@/components/meetings/MeetingCaptureModal', () => ({ MeetingCaptureModal: () => null }));
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

import Activities from './Activities';
import { toActivity } from '@/lib/api/adapters';
import { staffingCanAccess } from '@/lib/division';

const ROW = {
  id: 'act-1', activity_type: 'call', subject: 'Called the hiring manager',
  occurred_at: new Date().toISOString(), account_id: 'acc-1', account_name: 'Acme',
  requirement_id: 'req-1', requirement_title: 'Data platform', requirement_short_id: 'REQ-0042',
};

const draw = () => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <MemoryRouter><Activities /></MemoryRouter>
  </QueryClientProvider>,
);

beforeEach(() => {
  list.mockReset().mockResolvedValue({ items: [ROW], total: 1 });
});

describe('Activities - Talent Solutions', () => {
  it('lists the activity and links a Staffing opportunity to its page', async () => {
    staffing = true;
    draw();
    const link = await screen.findByRole('link', { name: /Data platform/ });
    expect(link).toHaveAttribute('href', '/requirements?requirement_id=req-1');
  });

  it('does not offer the Services-only ways to create an activity; tasks run in Staffing mode', async () => {
    staffing = true;
    draw();
    await screen.findByText('Called the hiring manager');
    expect(screen.queryByRole('button', { name: /Log a meeting/ })).toBeNull();
    expect(screen.queryByRole('button', { name: /Log Activity/ })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: /Tasks/ }));
    expect(screen.getByTestId('tasks-panel')).toHaveAttribute('data-staffing', 'true');
  });

  it('the control: Services still offers all three', async () => {
    staffing = false;
    draw();
    await screen.findByText('Called the hiring manager');
    expect(screen.getByRole('button', { name: /Log a meeting/ })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Log Activity/ })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /Tasks/ }));
    expect(screen.getByTestId('tasks-panel')).toHaveAttribute('data-staffing', 'false');
  });

  it('labels an activity by its Staffing opportunity before its account', () => {
    const a = toActivity(ROW);
    expect(a.relatedLink).toEqual({ kind: 'requirement', id: 'req-1', label: 'Data platform' });
    // Without an opportunity it still falls back to the account.
    expect(toActivity({ ...ROW, requirement_id: null, requirement_title: null }).relatedLink)
      .toEqual({ kind: 'account', id: 'acc-1', label: 'Acme' });
  });

  it('opens for Account Executives and the Head of Operations, not for recruiters', () => {
    expect(staffingCanAccess('/activities', 'account_manager')).toBe(true);
    expect(staffingCanAccess('/activities', 'staffing_head')).toBe(true);
    expect(staffingCanAccess('/activities', 'recruiter')).toBe(false);
  });
});
