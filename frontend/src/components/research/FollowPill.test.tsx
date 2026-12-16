import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it } from 'vitest';

import { TooltipProvider } from '@/components/ui/tooltip';
import type { AccountResearchStatus } from '@/lib/api/endpoints';

import { FollowPill, fetchFollowStatus, followPillWhy } from './FollowPill';

const wrap = (status: AccountResearchStatus | null | undefined) =>
  render(
    <MemoryRouter>
      <TooltipProvider>
        <FollowPill status={status} />
      </TooltipProvider>
    </MemoryRouter>,
  );

describe('FollowPill', () => {
  it('says Followed, with who and why, and opens Following', () => {
    wrap({ state: 'followed', reason: 'followed', followed_by: 'Srikanth', followed_at: '2026-12-02T10:35:05Z' });
    const pill = screen.getByTestId('follow-pill');
    expect(pill).toHaveTextContent('Followed');
    expect(pill).toHaveAttribute('href', '/following');
    expect(pill.getAttribute('aria-label')).toContain('by Srikanth');
  });

  it('says Watched, and names the open record that keeps it watched', () => {
    const s: AccountResearchStatus = { state: 'watched', reason: 'open_requirement', followed_by: null, followed_at: null };
    wrap(s);
    expect(screen.getByTestId('follow-pill')).toHaveTextContent('Watched');
    expect(followPillWhy(s)).toBe('It has an open opportunity, so it is checked for news every 6 hours.');
  });

  it('renders nothing for an account that is neither (researched once is not watched)', () => {
    wrap(undefined);
    expect(screen.queryByTestId('follow-pill')).toBeNull();
  });

  it('asks for nothing while research is unavailable to the viewer', async () => {
    // A recruiter, a Services user, or an org with research off: no request, no pill.
    await expect(fetchFollowStatus(['a1'], false)).resolves.toEqual({});
  });
});
