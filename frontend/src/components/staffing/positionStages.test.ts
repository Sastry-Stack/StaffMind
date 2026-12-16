/**
 * Where a role's open positions stand (Srikanth, 2026-12-08: "3 positions, all
 * 3 won't be submitted in one go — how do we show some are still sourcing?").
 */
import { describe, it, expect } from 'vitest';
import type { StaffingPosition } from '@/lib/api/endpoints';
import { positionName, positionNo, positionSpread, positionStage, spreadLabel } from './positionStages';

const seat = (outcome: string, kind?: string): StaffingPosition => ({
  id: Math.random().toString(36), seq: 1, outcome, outcome_reason: null, decided_by_name: null, decided_at: null,
  progress: kind ? { kind, interview_round: null, label: kind, occurred_on: '2026-12-01' } : null,
} as unknown as StaffingPosition);

describe('position numbers (2026-12-09: each role counts from 1)', () => {
  it('shows the number within the role, not the opportunity-wide seq', () => {
    expect(positionNo({ seq: 5, number: 1 })).toBe(1);
    // An older payload with no number still prints something true.
    expect(positionNo({ seq: 5 })).toBe(5);
    expect(positionName({ seq: 6, number: 2 }, '.NET Developer')).toBe('Position 2 of .NET Developer');
    expect(positionName({ seq: 6, number: 2 })).toBe('Position 2');
  });
});

describe('position steps (2026-12-10): Sourcing · Submitted · Interview · Offer', () => {
  it('reads a Sourcing or Offer step, so a position can go back or on', () => {
    expect(positionStage(seat('open', 'sourcing'))).toBe('sourcing');
    expect(positionStage(seat('open', 'offer'))).toBe('offer');
    const s = positionSpread([seat('open', 'offer'), seat('open', 'submittal')]);
    expect(s.counts.offer).toBe(1);
    expect(spreadLabel(s)).toBe('1 submitted · 1 offer');
  });
});

describe('positionStages', () => {
  it('places a position by its latest step', () => {
    expect(positionStage(seat('open'))).toBe('sourcing');
    expect(positionStage(seat('open', 'submittal'))).toBe('submitted');
    expect(positionStage(seat('open', 'interview_scheduled'))).toBe('interviewing');
    expect(positionStage(seat('open', 'interview_completed'))).toBe('interviewing');
  });

  it('flags open positions at different stages, and ignores decided ones', () => {
    const s = positionSpread([seat('open'), seat('open'), seat('open', 'submittal'), seat('won', 'interview_completed')]);
    expect(s.open).toBe(3);
    expect(s.counts).toEqual({ sourcing: 2, submitted: 1, interviewing: 0, offer: 0 });
    expect(s.mixed).toBe(true);
    expect(spreadLabel(s)).toBe('2 sourcing · 1 submitted');
  });

  it('is not mixed when every open position is at one stage', () => {
    expect(positionSpread([seat('open', 'submittal'), seat('open', 'submittal'), seat('lost')]).mixed).toBe(false);
    expect(positionSpread([]).open).toBe(0);
  });
});
