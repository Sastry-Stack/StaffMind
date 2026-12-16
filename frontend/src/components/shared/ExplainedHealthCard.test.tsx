/**
 * ExplainedHealthCard — the ONE card every explained health score renders through.
 *
 * It exists because a second score (contact relationship health) needed the
 * anatomy that was embedded in Accounts.tsx (rule 12). These tests hold the
 * contract that made the extraction worth doing:
 *
 *   • a number is NEVER shown without the factors that sum to it,
 *   • `score: null` renders an honest absence — no number, no gauge,
 *   • the source pill says what the caller can actually back (rule 3),
 *   • stated gaps are rendered, not quietly dropped.
 */
import { describe, it, expect } from 'vitest';
import { render, screen } from '@testing-library/react';

import { ExplainedHealthCard } from './ExplainedHealthCard';
import type { HealthFactor, HealthRubricRow } from './ExplainedHealthCard';

const FACTORS: HealthFactor[] = [
  { label: 'baseline', points: 10, evidence: 'Every contact with history starts at 10.' },
  { label: 'recency', points: 30, evidence: 'Last interaction 3 days ago — current.' },
  { label: 'commitment_reliability', points: -6, evidence: '1 commitment is overdue.' },
];

const RUBRIC: HealthRubricRow[] = [
  { label: 'baseline', max_points: 10, description: 'A record is not a relationship.' },
  { label: 'recency', max_points: 30, description: 'How recently you last interacted.' },
];

const scored = (over: Partial<Parameters<typeof ExplainedHealthCard>[0]> = {}) =>
  render(
    <ExplainedHealthCard
      title="Relationship health"
      score={34}
      band="watch"
      factors={FACTORS}
      sourceLabel="heuristic"
      sourceTitle="Deterministic arithmetic over logged activity rows."
      {...over}
    />,
  );

describe('ExplainedHealthCard', () => {
  it('shows the score with the band label and an accessible gauge', () => {
    scored();
    expect(screen.getByText('34')).toBeInTheDocument();
    expect(screen.getByText('Watch')).toBeInTheDocument();
    const gauge = screen.getByRole('progressbar');
    expect(gauge).toHaveAttribute('aria-valuenow', '34');
    expect(gauge).toHaveStyle({ width: '34%' });
  });

  it('never shows the number without the factors that produce it', () => {
    scored();
    // Every factor, its signed points, and its evidence are on screen.
    expect(screen.getByText('Recency')).toBeInTheDocument();
    expect(screen.getByText('+30')).toBeInTheDocument();
    expect(screen.getByText(/Last interaction 3 days ago/)).toBeInTheDocument();
    expect(screen.getByText('-6')).toBeInTheDocument();
    expect(screen.getByText(/1 commitment is overdue/)).toBeInTheDocument();
  });

  it('renders the caller-supplied source pill, not an AI claim of its own', () => {
    scored();
    const pill = screen.getByText('heuristic');
    expect(pill).toBeInTheDocument();
    expect(pill).toHaveAttribute('title', expect.stringContaining('Deterministic'));
    expect(screen.queryByText(/confidence/i)).not.toBeInTheDocument();
  });

  it('renders an honest absence when there is no score — no number, no gauge', () => {
    scored({
      score: null,
      band: 'unestablished',
      factors: [],
      why: 'No call, meeting, email, or note has been logged with this contact yet.',
    });
    expect(screen.getByText('Not established')).toBeInTheDocument();
    expect(screen.getByText(/No call, meeting, email, or note/)).toBeInTheDocument();
    expect(screen.queryByRole('progressbar')).not.toBeInTheDocument();
    expect(screen.queryByText('/100')).not.toBeInTheDocument();
    // The old placeholder promised a score was on its way. This must not.
    expect(screen.queryByText(/pending/i)).not.toBeInTheDocument();
  });

  it('renders a score of 0 as a real measurement, not as an absence', () => {
    scored({ score: 0, band: 'at_risk' });
    expect(screen.getByRole('progressbar')).toHaveAttribute('aria-valuenow', '0');
    expect(screen.queryByText('Not established')).not.toBeInTheDocument();
  });

  it('exposes the scoring model behind a "how is this scored?" control', () => {
    scored({ rubric: RUBRIC, maxScore: 95 });
    expect(
      screen.getByRole('button', { name: /How is Relationship health calculated\?/i }),
    ).toBeInTheDocument();
  });

  it('omits the rubric control when the caller supplies no rubric', () => {
    scored({ rubric: [] });
    expect(screen.queryByRole('button', { name: /How is/i })).not.toBeInTheDocument();
  });

  it('leads with the verdict so the user is not made to add up the rows', () => {
    scored({
      verdict: 'Cooling — 47 days since the last touch and 1 attempt went unanswered.',
      nextAction: 'Book a touchpoint — it has been 47 days.',
    });
    expect(screen.getByText(/Cooling — 47 days since the last touch/)).toBeInTheDocument();
    expect(screen.getByText('Next')).toBeInTheDocument();
    expect(screen.getByText(/Book a touchpoint/)).toBeInTheDocument();
  });

  it('still tells an unscored contact what to do, without repeating itself', () => {
    scored({
      score: null,
      band: 'unestablished',
      factors: [],
      why: 'No call, meeting, email, or note has been logged with this contact yet.',
      verdict: 'No relationship history yet — nothing to measure.',
      nextAction: 'Log your first call, meeting, or email with them and the score appears.',
    });
    // The band label + why already carry the verdict here, so it is not
    // repeated a third time — but the action still shows.
    expect(screen.getByText(/Log your first call/)).toBeInTheDocument();
    expect(screen.queryByText(/nothing to measure/)).not.toBeInTheDocument();
  });

  it('renders stated gaps as visible absences', () => {
    scored({ honestGaps: ['Sentiment is not computed anywhere in the platform.'] });
    expect(screen.getByText(/Not counted:/)).toBeInTheDocument();
    expect(screen.getByText(/Sentiment is not computed/)).toBeInTheDocument();
  });

  it('clamps the gauge width for an out-of-range score instead of overflowing', () => {
    scored({ score: 140, band: 'healthy' });
    expect(screen.getByRole('progressbar')).toHaveStyle({ width: '100%' });
  });
});
