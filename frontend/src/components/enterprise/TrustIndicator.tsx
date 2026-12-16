/**
 * TrustIndicator — the autonomy / trust posture of an AI action or agent.
 *
 * This shows the GOVERNED autonomy level (L0–L4) and/or an earned trust score
 * — NOT model confidence. Per the constitution, confidence without calibration
 * is never displayed; this component deliberately has no "confidence" input.
 *
 *   L0 suggest · L1 approval required · L2 approval by exception ·
 *   L3 auto-execute w/ undo · L4 autonomous w/ continuous audit
 */
import * as React from 'react';
import { cn } from '@/lib/utils';
import { Tone, toneClasses } from './tone';

export type AutonomyLevel = 0 | 1 | 2 | 3 | 4;

const LEVEL_LABEL: Record<AutonomyLevel, string> = {
  0: 'Suggest only',
  1: 'Approval required',
  2: 'Approval by exception',
  3: 'Auto-execute · undo',
  4: 'Autonomous · audited',
};

// Higher autonomy is not "better" — it's just more independent. Use a calm
// scale: low levels neutral/info, high levels primary. Never destructive.
const LEVEL_TONE: Record<AutonomyLevel, Tone> = {
  0: 'neutral',
  1: 'info',
  2: 'info',
  3: 'primary',
  4: 'primary',
};

export interface TrustIndicatorProps {
  /** Governed autonomy level 0..4. */
  level: AutonomyLevel;
  /** Optional earned trust score 0..100 (rendered as pips + value). */
  trustScore?: number;
  /** Compact chip (label hidden, just "L2"). */
  compact?: boolean;
  className?: string;
}

export const TrustIndicator = ({ level, trustScore, compact = false, className }: TrustIndicatorProps) => {
  const c = toneClasses(LEVEL_TONE[level]);
  const pct = typeof trustScore === 'number' ? Math.max(0, Math.min(100, trustScore)) : null;
  return (
    <span
      className={cn(
        'inline-flex items-center gap-1.5 rounded-md border px-2 py-0.5 text-[11px] font-medium',
        c.soft, c.text, c.border, className,
      )}
      title={`Autonomy L${level} — ${LEVEL_LABEL[level]}${pct !== null ? ` · trust ${pct}/100` : ''}`}
    >
      <span className="font-semibold tabular-nums">L{level}</span>
      {!compact && <span className="opacity-90">{LEVEL_LABEL[level]}</span>}
      {pct !== null && (
        <span className="ml-0.5 flex items-center gap-px" aria-hidden>
          {[0, 1, 2, 3, 4].map((i) => (
            <span
              key={i}
              className={cn('h-2.5 w-1 rounded-sm', i < Math.round(pct / 20) ? c.solid : 'bg-current/20')}
            />
          ))}
        </span>
      )}
    </span>
  );
};

export { LEVEL_LABEL as autonomyLevelLabel };
export default TrustIndicator;
