/**
 * Opened from Today's Meetings cards (2026-12-14): the Activities list asks
 * the server for exactly the meetings the card counted, says so in a chip,
 * and the chip clears back to every activity. An empty answer ("none this
 * week") is shown with its chip, not as "No activities logged".
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

const list = vi.fn();
vi.mock('@/lib/api/endpoints', async (orig) => ({
  ...(await orig<typeof import('@/lib/api/endpoints')>()),
  Activities: { list: (...a: unknown[]) => list(...a) },
}));
vi.mock('@/lib/division', async (orig) => ({
  ...(await orig<typeof import('@/lib/division')>()),
  useDivision: () => ({ isStaffing: true, division: 'staffing', ready: true }),
}));
vi.mock('@/components/tasks/MyTasksPanel', () => ({ MyTasksPanel: () => null }));
vi.mock('@/components/meetings/MeetingCaptureModal', () => ({ MeetingCaptureModal: () => null }));
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

import Activities from './Activities';
import { meetingsHref, meetingsLabel, readMeetingsFilter } from '@/components/staffing/meetingsLink';

const MEETING = {
  id: 'm-1', activity_type: 'meeting', subject: 'Intro with the hiring manager',
  occurred_at: new Date().toISOString(), account_id: 'acc-1', account_name: 'Acme',
  meeting_source: 'net_new_lead_list',
};

const Where = () => <div data-testid="where">{useLocation().search}</div>;

const draw = (url: string) => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <MemoryRouter initialEntries={[url]}>
      <Routes><Route path="/activities" element={<><Activities /><Where /></>} /></Routes>
    </MemoryRouter>
  </QueryClientProvider>,
);

beforeEach(() => { list.mockReset().mockResolvedValue({ items: [MEETING], total: 1 }); });

describe('Activities opened from a Today Meetings card', () => {
  it('asks the server for the same meetings and names them in a chip', async () => {
    draw('/activities?meetings=week&new=1&mine=1');
    expect(await screen.findByTestId('meetings-filter')).toHaveTextContent('Your new meetings this week · 1');
    expect(list).toHaveBeenCalledWith(expect.objectContaining({
      activity_type: 'meeting', period: 'week', meeting_source: 'net_new_lead_list', mine: true,
    }));
  });

  it('the chip clears back to every activity', async () => {
    draw('/activities?meetings=month');
    fireEvent.click(await screen.findByTestId('meetings-filter-clear'));
    await waitFor(() => expect(screen.getByTestId('where').textContent).toBe(''));
    expect(screen.queryByTestId('meetings-filter')).toBeNull();
    const last = list.mock.calls.at(-1)?.[0] as Record<string, unknown>;
    expect(last.period).toBeUndefined();
  });

  it('none this week is an answer, shown with its chip', async () => {
    list.mockResolvedValue({ items: [], total: 0 });
    draw('/activities?meetings=week');
    expect(await screen.findByTestId('meetings-filter')).toHaveTextContent('Meetings this week · 0');
  });

  it('an ordinary visit has no chip and no meeting filter', async () => {
    draw('/activities');
    await screen.findByText('Intro with the hiring manager');
    expect(screen.queryByTestId('meetings-filter')).toBeNull();
    expect((list.mock.calls[0][0] as Record<string, unknown>).activity_type).toBeUndefined();
  });

  it('the link a card writes is the filter the page reads', () => {
    const f = { period: 'month' as const, newOnly: true, mine: false };
    expect(readMeetingsFilter(new URL(meetingsHref(f), 'http://x').searchParams)).toEqual(f);
    expect(meetingsLabel(f)).toBe('New meetings this month');
    expect(readMeetingsFilter(new URLSearchParams('meetings=decade'))).toBeNull();
    expect(meetingsLabel({ period: 'all', newOnly: false, mine: true })).toBe('Your meetings all time');
  });
});
