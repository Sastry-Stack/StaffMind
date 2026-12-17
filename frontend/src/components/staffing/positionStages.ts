import type { StaffingPosition } from '@/lib/api/endpoints';

export type PositionStageKey = 'sourcing' | 'submitted' | 'interviewing' | 'offer';

export const positionNo = (p: Pick<StaffingPosition, 'number' | 'seq'>): number => p.number ?? p.seq;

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

export const spreadLabel = (s: PositionSpread): string =>
  (['sourcing', 'submitted', 'interviewing', 'offer'] as PositionStageKey[])
    .filter((k) => s.counts[k] > 0)
    .map((k) => `${s.counts[k]} ${k}`)
    .join(' · ');
