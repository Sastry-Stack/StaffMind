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
  info?: React.ReactNode;
  infoTrigger?: 'hover' | 'click';
  sublabel?: React.ReactNode;
  delta?: { value: string; direction: 'up' | 'down' | 'flat'; positive?: boolean } | null;
  href?: string;
  footer?: React.ReactNode;
  className?: string;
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
