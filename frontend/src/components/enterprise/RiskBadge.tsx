/**
 * RiskBadge — a consistent risk-level chip.
 *
 * Accepts either a level string (low | medium | high | critical) or a numeric
 * risk score (with an optional max) and renders a toned chip. Purely a
 * presentation of a risk value the backend already computed — it never
 * derives risk itself (the Deal Coach owns risk).
 */
import * as React from 'react';
import { AlertTriangle, ShieldAlert, ShieldCheck, ShieldQuestion } from 'lucide-react';
import { cn } from '@/lib/utils';
import { Tone, toneClasses } from './tone';

export type RiskLevel = 'low' | 'medium' | 'high' | 'critical';

const LEVEL_TONE: Record<RiskLevel, Tone> = {
  low: 'success',
  medium: 'warning',
  high: 'destructive',
  critical: 'destructive',
};

const LEVEL_ICON: Record<RiskLevel, React.ComponentType<{ className?: string }>> = {
  low: ShieldCheck,
  medium: ShieldQuestion,
  high: ShieldAlert,
  critical: AlertTriangle,
};

/** Map a 0..max score onto a level. Thresholds mirror the coach bands. */
export const scoreToLevel = (score: number, max = 10): RiskLevel => {
  const pct = max > 0 ? score / max : 0;
  if (pct >= 0.6) return 'critical';
  if (pct >= 0.4) return 'high';
  if (pct >= 0.2) return 'medium';
  return 'low';
};

export interface RiskBadgeProps {
  /** Explicit level, or omit and pass `score`. */
  level?: RiskLevel;
  /** Numeric score — mapped to a level via `scoreToLevel`. */
  score?: number;
  scoreMax?: number;
  /** Show the numeric score alongside the level label. */
  showScore?: boolean;
  showIcon?: boolean;
  size?: 'sm' | 'md';
  className?: string;
}

export const RiskBadge = ({
  level,
  score,
  scoreMax = 10,
  showScore = false,
  showIcon = true,
  size = 'sm',
  className,
}: RiskBadgeProps) => {
  const resolved: RiskLevel = level ?? (typeof score === 'number' ? scoreToLevel(score, scoreMax) : 'low');
  const c = toneClasses(LEVEL_TONE[resolved]);
  const Icon = LEVEL_ICON[resolved];
  return (
    <span
      className={cn(
        'inline-flex items-center gap-1 rounded-full border font-medium capitalize',
        c.soft, c.text, c.border,
        size === 'sm' ? 'px-2 py-0.5 text-[11px]' : 'px-2.5 py-1 text-xs',
        className,
      )}
      title={typeof score === 'number' ? `Risk score ${score}/${scoreMax}` : `Risk: ${resolved}`}
    >
      {showIcon && <Icon className="h-3 w-3" aria-hidden />}
      {resolved}
      {showScore && typeof score === 'number' && (
        <span className="tabular-nums opacity-70">· {score}/{scoreMax}</span>
      )}
    </span>
  );
};

export default RiskBadge;
