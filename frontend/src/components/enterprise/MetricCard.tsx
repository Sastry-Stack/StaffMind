/**
 * MetricCard — the dense, executive metric tile.
 *
 * Deliberately lean (no tilt / count-up / glow) for an Azure/Datadog/Stripe
 * feel. This is the enterprise-standard metric surface, used for every
 * plain revenue/record metric tile app-wide: RevenueAttainment, QuotaDashboard,
 * RegionalDashboard, Forecasting, Accounts (grid KPI row + detail mini-tiles),
 * and DealDetail's key-metrics strip. (The old dashboard KpiCard "deck" was
 * superseded by this and deleted in Wave 4 when its host pages merged into
 * "My Revenue".) For a heavier, decorative quick-action tile, see
 * `components/ui/DeckCard.tsx` instead.
 *
 * Supports provenance (evidence) and an updated timestamp so a number always
 * explains where it came from and how fresh it is.
 */
import * as React from 'react';
import { Link } from 'react-router-dom';
import { ArrowUpRight, LucideIcon, TrendingDown, TrendingUp } from 'lucide-react';
import { cn } from '@/lib/utils';
import { Tone, toneClasses } from './tone';
import { InfoHint } from './InfoHint';

export interface MetricCardProps {
  label: string;
  value: React.ReactNode;
  icon?: LucideIcon;
  tone?: Tone;
  /** Hover explanation of how `value` is calculated — an (i) icon next to
   *  the label. Omit when there's nothing beyond the label to explain. */
  info?: React.ReactNode;
  /** 'click' opens `info` as a popup instead of a hover tooltip — for a
   *  worked calculation (see InfoHint). */
  infoTrigger?: 'hover' | 'click';
  /** Secondary line under the value. */
  sublabel?: React.ReactNode;
  /** Delta / trend chip. */
  delta?: { value: string; direction: 'up' | 'down' | 'flat'; /** up isn't always good */ positive?: boolean } | null;
  /** Click-through target. */
  href?: string;
  /** Provenance / freshness slot (e.g. an <EvidencePill> or "Updated 2m ago"). */
  footer?: React.ReactNode;
  className?: string;
  /** Override the value line's classes (e.g. a smaller/no-wrap size for a
   *  compact tile row). Composed after the default text-2xl via twMerge. */
  valueClassName?: string;
}

export const MetricCard = ({
  label,
  value,
  icon: Icon,
  tone = 'neutral',
  info,
  infoTrigger,
  sublabel,
  delta,
  href,
  footer,
  className,
  valueClassName,
}: MetricCardProps) => {
  const c = toneClasses(tone);
  const DeltaIcon = delta?.direction === 'down' ? TrendingDown : TrendingUp;
  const deltaPositive = delta?.positive ?? delta?.direction === 'up';

  const body = (
    <div
      className={cn(
        'group h-full rounded-lg border border-border bg-card p-4 transition-colors',
        href && 'hover:border-primary/40',
        className,
      )}
    >
      <div className="flex items-start justify-between gap-2">
        {/* min-w-0 + truncate: the label gives way so the delta chip never
            wraps — a wrapped chip made neighboring tiles' values sit at
            different heights (misaligned rows in the tile grids). */}
        <div className="flex min-w-0 items-center gap-2">
          {Icon && (
            <div className={cn('flex h-7 w-7 shrink-0 items-center justify-center rounded-md', c.soft, c.text)}>
              <Icon className="h-4 w-4" />
            </div>
          )}
          <span className="truncate text-xs font-medium text-muted-foreground" title={label}>{label}</span>
          {info && <InfoHint trigger={infoTrigger}>{info}</InfoHint>}
        </div>
        {delta && delta.direction !== 'flat' && (
          <span
            className={cn(
              'inline-flex shrink-0 items-center gap-0.5 whitespace-nowrap rounded-full px-1.5 py-0.5 text-xs font-semibold',
              deltaPositive ? 'bg-success/10 text-success' : 'bg-destructive/10 text-destructive',
            )}
          >
            <DeltaIcon className="h-3 w-3" /> {delta.value}
          </span>
        )}
        {href && <ArrowUpRight className="h-3.5 w-3.5 text-muted-foreground opacity-0 transition-opacity group-hover:opacity-100" />}
      </div>
      <div className={cn('mt-2 text-lg font-semibold tabular-nums leading-tight tracking-tight break-words', valueClassName)}>{value}</div>
      {sublabel && <div className="mt-1.5 text-xs text-muted-foreground">{sublabel}</div>}
      {footer && <div className="mt-2 flex items-center gap-1.5">{footer}</div>}
    </div>
  );

  return href ? <Link to={href} className="block h-full">{body}</Link> : body;
};

export default MetricCard;
