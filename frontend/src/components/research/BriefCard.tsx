/**
 * The one card shell every section of the brief wears: a heading, a short
 * line saying what is inside, an optional action on the right, then the body.
 */
import type { ReactNode } from 'react';

import { cn } from '@/lib/utils';

export const BriefCard = ({ title, meta, action, children, className }: {
  title: string;
  meta?: ReactNode;
  action?: ReactNode;
  children: ReactNode;
  className?: string;
}) => (
  <section className={cn('rounded-xl border border-border bg-card shadow-card', className)}>
    <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1 border-b border-border px-4 py-3">
      <h2 className="text-sm font-semibold text-foreground">{title}</h2>
      {meta && <span className="text-xs text-muted-foreground">{meta}</span>}
      {action && <span className="ml-auto">{action}</span>}
    </div>
    <div className="px-4 py-3">{children}</div>
  </section>
);

/** The small outline action used inside the brief's cards. */
export const cardActionClass =
  'inline-flex items-center gap-1 rounded-md border border-border bg-card px-2 py-0.5 text-xs font-medium hover:bg-accent disabled:opacity-50';

/** A small tag: New, Likely, a tone, a kind. */
export const Tag = ({ children, tone }: { children: ReactNode; tone?: 'new' | 'good' | 'watch' | 'mixed' | 'plain' }) => (
  <span
    className={cn(
      'inline-flex items-center rounded border px-1.5 py-px text-xs font-medium',
      tone === 'new' && 'border-primary/40 bg-primary/10 text-primary',
      tone === 'good' && 'border-emerald-500/40 bg-emerald-500/10 text-emerald-700 dark:text-emerald-400',
      tone === 'watch' && 'border-amber-500/40 bg-amber-500/10 text-amber-700 dark:text-amber-400',
      (tone === 'mixed' || tone === 'plain' || !tone) && 'border-border bg-muted text-muted-foreground',
    )}
  >
    {children}
  </span>
);
