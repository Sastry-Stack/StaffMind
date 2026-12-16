/**
 * Where each OPEN position of a role stands, on the role's stage tracker.
 *
 * Srikanth, 2026-12-08 demo: "3 positions are there, all 3 won't be submitted
 * in one go — how do we show it if some are still sourcing?" The role has ONE
 * stage (its owner sets it), but its positions move separately. This reads
 * each open position's latest logged step (`progress`, 0114) and places it on
 * the same tracker:
 *   nothing logged yet / Sourcing → Sourcing
 *   Submitted                     → Submitted
 *   any interview step            → Interviewing
 *   Offer                         → Offer
 * (2026-12-10: a position can be put back to Sourcing or on to Offer.)
 * Decided positions (won/lost) are not on the tracker — they are finished.
 *
 * `mixed` is true when the open positions are not all at one stage; the page
 * then shows the role's stage in amber with the spread, so "Interviewing"
 * never hides two positions nobody has submitted for yet.
 */
import type { StaffingPosition } from '@/lib/api/endpoints';

export type PositionStageKey = 'sourcing' | 'submitted' | 'interviewing' | 'offer';

/** The number a screen shows for a position: its place WITHIN ITS ROLE
 *  (the server's `number`), never the opportunity-wide `seq` - a role's list
 *  read "5, 6, 7, 8" after the first role's four seats. */
export const positionNo = (p: Pick<StaffingPosition, 'number' | 'seq'>): number => p.number ?? p.seq;

/** How a message names a position: "Position 2 of .NET Developer". */
export const positionName = (p: Pick<StaffingPosition, 'number' | 'seq'>, roleTitle?: string | null): string =>
  `Position ${positionNo(p)}${roleTitle ? ` of ${roleTitle}` : ''}`;

export const positionStage = (p: StaffingPosition): PositionStageKey => {
  const kind = p.progress?.kind;
  if (!kind || kind === 'sourcing') return 'sourcing';
  if (kind === 'submittal') return 'submitted';
  if (kind === 'offer') return 'offer';
  return 'interviewing';
};

export type PositionSpread = {
  counts: Record<PositionStageKey, number>;
  open: number;
  /** Open positions are at more than one stage. */
  mixed: boolean;
};

export const positionSpread = (seats: StaffingPosition[]): PositionSpread => {
  const counts: Record<PositionStageKey, number> = { sourcing: 0, submitted: 0, interviewing: 0, offer: 0 };
  let open = 0;
  for (const p of seats) {
    if (p.outcome !== 'open') continue;
    open += 1;
    counts[positionStage(p)] += 1;
  }
  const atStages = Object.values(counts).filter((n) => n > 0).length;
  return { counts, open, mixed: atStages > 1 };
};

/** "2 sourcing · 1 submitted" — stages in tracker order, empty ones left out. */
export const spreadLabel = (s: PositionSpread): string =>
  (['sourcing', 'submitted', 'interviewing', 'offer'] as PositionStageKey[])
    .filter((k) => s.counts[k] > 0)
    .map((k) => `${s.counts[k]} ${k}`)
    .join(' · ');
