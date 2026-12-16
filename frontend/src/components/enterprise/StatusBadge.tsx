/**
 * StatusBadge — a small, consistent status chip for domain states across the
 * app (opportunity stage, close outcome, approval status, quote status,
 * contract status, account status, agent HITL, etc.).
 *
 * Pass a raw backend `status` string and it maps to a tone + humanised label
 * from a shared dictionary; pass an explicit `tone`/`label` to override.
 * Unknown statuses fall back to neutral + a title-cased label — never a crash,
 * never a fabricated meaning.
 */
import * as React from 'react';
import { cn } from '@/lib/utils';
import { Tone, toneClasses } from './tone';

const titleCase = (s: string) =>
  s.replace(/[_-]+/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase());

/** status (lowercased) → tone. Covers the statuses seen across the platform. */
const STATUS_TONE: Record<string, Tone> = {
  // outcomes / wins
  won: 'success', closed_won: 'success', accepted: 'success', approved: 'success',
  executed: 'success', active: 'success', active_customer: 'success', healthy: 'success',
  completed: 'success', synced: 'success', converted: 'success',
  // in-flight / neutral progress
  pending: 'warning', pending_approval: 'warning', in_review: 'warning', requested: 'warning',
  negotiating: 'warning', escalated: 'warning', processing: 'warning', in_window: 'warning',
  sent: 'info', draft: 'neutral', open: 'info', qualifying: 'info', developing: 'info',
  proposing: 'info', closing: 'info', prospect: 'neutral', not_required: 'neutral',
  // bad outcomes
  lost: 'destructive', closed_lost: 'destructive', rejected: 'destructive', declined: 'destructive',
  disqualified: 'destructive',
  cancelled: 'neutral', failed: 'destructive', overdue: 'destructive', blocked: 'destructive',
  at_risk: 'destructive',
};

export interface StatusBadgeProps {
  status: string;
  /** Override the auto tone. */
  tone?: Tone;
  /** Override the humanised label. */
  label?: string;
  /** Show the leading status dot (default true). */
  dot?: boolean;
  size?: 'sm' | 'md';
  className?: string;
}

export const StatusBadge = ({
  status,
  tone,
  label,
  dot = true,
  size = 'sm',
  className,
}: StatusBadgeProps) => {
  const key = (status ?? '').toLowerCase().trim();
  const t = tone ?? STATUS_TONE[key] ?? 'neutral';
  const c = toneClasses(t);
  return (
    <span
      className={cn(
        'inline-flex items-center gap-1.5 rounded-full border font-medium',
        c.soft, c.text, c.border,
        size === 'sm' ? 'px-2 py-0.5 text-[11px]' : 'px-2.5 py-1 text-xs',
        className,
      )}
    >
      {dot && <span className={cn('h-1.5 w-1.5 rounded-full', c.dot)} aria-hidden />}
      {label ?? (key ? titleCase(key) : 'Unknown')}
    </span>
  );
};

export default StatusBadge;
