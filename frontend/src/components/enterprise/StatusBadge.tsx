import * as React from 'react';
import { cn } from '@/lib/utils';
import { Tone, toneClasses } from './tone';

const titleCase = (s: string) =>
  s.replace(/[_-]+/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase());

const STATUS_TONE: Record<string, Tone> = {
  won: 'success', closed_won: 'success', accepted: 'success', approved: 'success',
  executed: 'success', active: 'success', active_customer: 'success', healthy: 'success',
  completed: 'success', synced: 'success', converted: 'success',
  pending: 'warning', pending_approval: 'warning', in_review: 'warning', requested: 'warning',
  negotiating: 'warning', escalated: 'warning', processing: 'warning', in_window: 'warning',
  sent: 'info', draft: 'neutral', open: 'info', qualifying: 'info', developing: 'info',
  proposing: 'info', closing: 'info', prospect: 'neutral', not_required: 'neutral',
  lost: 'destructive', closed_lost: 'destructive', rejected: 'destructive', declined: 'destructive',
  disqualified: 'destructive',
  cancelled: 'neutral', failed: 'destructive', overdue: 'destructive', blocked: 'destructive',
  at_risk: 'destructive',
};

export interface StatusBadgeProps {
  status: string;
  tone?: Tone;
  label?: string;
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
