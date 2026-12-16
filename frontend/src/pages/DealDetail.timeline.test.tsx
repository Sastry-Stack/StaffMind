/**
 * Living Timeline — collapsed to the 3 most recent events by default.
 *
 * Everything merges into this one stream (activities, proposal versions, AI
 * actions, approvals, contract events, risk assessments), so on a busy deal it
 * grew without bound and pushed the rest of the workspace off the screen.
 *
 * The rule that matters beyond "show 3": the collapse must never read as the
 * whole history. The control names the number hidden, and expanding shows the
 * complete stream — a silent truncation on a revenue record is worse than a
 * long list, because a reviewer cannot tell what they are not seeing.
 */
import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';

vi.mock('@/lib/format', async (orig) => ({
  ...(await orig<Record<string, unknown>>()),
}));

import { WorkspaceTimeline } from './DealDetail';

const ev = (n: number) => ({
  kind: 'activity',
  title: `Event number ${n}`,
  ts: `2026-07-2${(n % 9) + 1}T10:00:00Z`,
  source: 'seller',
  ref: { type: 'activity', id: `a-${n}` },
});

/** A ready `useRemoteData` state — the component takes it as a prop. */
const okState = (count: number) =>
  ({
    status: 'ok',
    data: { timeline: Array.from({ length: count }, (_, i) => ev(i + 1)) },
    retry: vi.fn(),
    refreshing: false,
  }) as never;

const renderTimeline = (count: number) =>
  render(
    <MemoryRouter>
      <WorkspaceTimeline state={okState(count)} />
    </MemoryRouter>,
  );

describe('Living Timeline — default collapse', () => {
  it('shows only the first 3 events out of many', () => {
    renderTimeline(9);
    expect(screen.getByText('Event number 1')).toBeInTheDocument();
    expect(screen.getByText('Event number 3')).toBeInTheDocument();
    expect(screen.queryByText('Event number 4')).not.toBeInTheDocument();
  });

  it('names how many are hidden, so the list cannot pass for the whole history', () => {
    renderTimeline(9);
    expect(screen.getByRole('button', { name: /show 6 more events/i })).toBeInTheDocument();
  });

  it('reveals every event on Show more', () => {
    renderTimeline(9);
    fireEvent.click(screen.getByRole('button', { name: /show 6 more/i }));
    for (let n = 1; n <= 9; n += 1) {
      expect(screen.getByText(`Event number ${n}`)).toBeInTheDocument();
    }
  });

  it('collapses again, reporting the true total', () => {
    renderTimeline(9);
    fireEvent.click(screen.getByRole('button', { name: /show 6 more/i }));
    fireEvent.click(screen.getByRole('button', { name: /show fewer/i }));
    expect(screen.queryByText('Event number 4')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: /show 6 more/i })).toBeInTheDocument();
  });

  it('offers no control when everything already fits', () => {
    renderTimeline(3);
    expect(screen.getByText('Event number 3')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /show/i })).not.toBeInTheDocument();
  });

  it('uses the singular when exactly one is hidden', () => {
    renderTimeline(4);
    expect(screen.getByRole('button', { name: /show 1 more event$/i })).toBeInTheDocument();
  });

  it('exposes aria-expanded so the control is not a mystery to a screen reader', () => {
    renderTimeline(9);
    const btn = screen.getByRole('button', { name: /show 6 more/i });
    expect(btn).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(btn);
    expect(screen.getByRole('button', { name: /show fewer/i })).toHaveAttribute(
      'aria-expanded',
      'true',
    );
  });
});

/**
 * Buying-committee engagement badge.
 *
 * Reported 2026-07-28: "what is this cold" — the badge printed the raw domain
 * token, so a user could not tell what it meant, and it collapsed two very
 * different situations into one word: never contacted on this deal at all
 * (last_touch_days null) versus contacted but going stale. On the reported card
 * both contacts were the FIRST case, which is the alarming one.
 */
import { committeeEngagementBadge } from './DealDetail';

describe('committee engagement badge', () => {
  it('says NEVER CONTACTED when there is no activity at all — not "cold"', () => {
    const b = committeeEngagementBadge('cold', null);
    expect(b.text).toBe('Never contacted');
    expect(b.text).not.toMatch(/cold/i);
    expect(b.hint).toMatch(/no activity logged/i);
  });

  it('distinguishes never-contacted from gone-quiet', () => {
    expect(committeeEngagementBadge('cold', null).text).not.toBe(
      committeeEngagementBadge('cold', 40).text,
    );
  });

  it('says GONE QUIET, with the day count in the hint, for a stale contact', () => {
    const b = committeeEngagementBadge('cold', 40);
    expect(b.text).toBe('Gone quiet');
    expect(b.hint).toContain('40');
  });

  it('says ACTIVE for an engaged contact', () => {
    const b = committeeEngagementBadge('engaged', 3);
    expect(b.text).toBe('Active');
    expect(b.tone).toMatch(/success/);
  });

  it('never leaks a raw domain token to the user', () => {
    for (const [eng, days] of [['cold', null], ['cold', 40], ['engaged', 3]] as const) {
      expect(committeeEngagementBadge(eng, days).text).not.toMatch(/^(cold|engaged)$/i);
    }
  });

  it('treats a missing engagement value as quiet rather than crashing', () => {
    expect(committeeEngagementBadge(undefined, 40).text).toBe('Gone quiet');
  });
});
