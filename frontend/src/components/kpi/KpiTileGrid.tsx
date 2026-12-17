import { useNavigate } from 'react-router-dom';
import {
  BarChart3, CalendarClock, CircleDollarSign, Clock, Inbox,
  Layers, PackageCheck, Percent, Scale, Target, TrendingUp, Trophy,
  UserCheck, UserPlus, TrendingDown, ArrowUpRight,
} from 'lucide-react';
import type { LucideIcon } from 'lucide-react';

import type { KpiTile } from '@/lib/api/endpoints';
import { formatMoneyShort } from '@/lib/format';
import { MetricCard } from '@/components/enterprise';
import { toneClasses, type Tone } from '@/components/enterprise/tone';
import { cn } from '@/lib/utils';

const ICONS: Record<string, LucideIcon> = {
  attainment: Target, gap: Scale, coverage: Layers,
  booked: TrendingUp, weighted_pipeline: BarChart3, won: CircleDollarSign,
  qualified_leads: UserCheck, new_leads: Inbox,
  handoffs_pending: PackageCheck, actuals_fresh: Clock,
  open_opps: Layers, won_period: Trophy, win_rate: Percent, closing_soon: CalendarClock,
  open_leads: Inbox, new_period: UserPlus, conversion_rate: Percent,
};

const PERIOD_SUFFIX = /\s+this\s+(week|month|quarter|year)$/i;

export const shortTileLabel = (label: string): string =>
  label.replace(PERIOD_SUFFIX, '').trim() || label;

function tileValue(t: KpiTile): string {
  switch (t.unit) {
    case 'currency': return formatMoneyShort(t.value, t.currency ?? 'USD');
    case 'percent': return `${t.value.toFixed(0)}%`;
    case 'ratio': return `${t.value.toFixed(1)}×`;
    default: return String(t.value);
  }
}

function tileTone(t: KpiTile): Tone {
  if (t.key === 'gap') return t.value > 0 ? 'warning' : 'success';
  if (t.key === 'coverage') return t.value >= 3 ? 'success' : 'warning';
  if (t.key === 'attainment' || t.key === 'win_rate' || t.key === 'conversion_rate') return 'primary';
  if (t.key === 'booked' || t.key === 'won_period') return 'success';
  return 'neutral';
}

function TileCard({ t, onDrill }: { t: KpiTile; onDrill: (to: string) => void }) {
  const card = (
    <MetricCard
      label={t.label}
      value={tileValue(t)}
      icon={ICONS[t.key]}
      tone={tileTone(t)}
      sublabel={t.so_what}
      delta={t.delta ?? null}
      valueClassName="text-xl"
    />
  );
  return t.drill_to ? (
    <button onClick={() => onDrill(t.drill_to!)} className="text-left"
            aria-label={`${t.label} — open details`}>
      {card}
    </button>
  ) : (
    <div>{card}</div>
  );
}

function DenseTile({ t, onDrill }: { t: KpiTile; onDrill: (to: string) => void }) {
  const c = toneClasses(tileTone(t));
  const delta = t.delta ?? null;
  const DeltaIcon = delta?.direction === 'down' ? TrendingDown : TrendingUp;
  const deltaPositive = delta?.positive ?? delta?.direction === 'up';
  const inner = (
    <div
      className={cn(
        'group flex h-full w-full min-w-0 items-center gap-3 rounded-lg px-2 py-1 transition-colors',
        t.drill_to && 'hover:bg-accent/50',
      )}
    >
      <span className={cn('shrink-0 text-2xl font-bold leading-none tabular-nums tracking-tight', c.text)}>
        {tileValue(t)}
      </span>
      <div className="min-w-0 flex-1">
        <div className="flex items-center gap-1.5">
          <span
            className="truncate whitespace-nowrap text-[11px] font-semibold uppercase tracking-wide text-muted-foreground"
            title={t.label}
          >
            {shortTileLabel(t.label)}
          </span>
          {delta && delta.direction !== 'flat' && (
            <span
              className={cn(
                'inline-flex shrink-0 items-center gap-0.5 whitespace-nowrap rounded-full px-1.5 py-0.5 text-[11px] font-semibold',
                deltaPositive ? 'bg-success/10 text-success' : 'bg-destructive/10 text-destructive',
              )}
            >
              <DeltaIcon className="h-3 w-3" />
              {delta.value}
            </span>
          )}
        </div>
        {t.so_what && (
          <p className="truncate text-xs text-muted-foreground" title={t.so_what}>
            {t.so_what}
          </p>
        )}
      </div>
      {t.drill_to && (
        <ArrowUpRight className="h-3.5 w-3.5 shrink-0 text-muted-foreground opacity-0 transition-opacity group-hover:opacity-100" />
      )}
    </div>
  );
  return t.drill_to ? (
    <button
      onClick={() => onDrill(t.drill_to!)}
      className="block h-full w-full min-w-0 text-left"
      aria-label={`${t.label} — open details`}
    >
      {inner}
    </button>
  ) : (
    <div className="h-full w-full min-w-0">{inner}</div>
  );
}

export function KpiTileGrid({
  tiles, columns = 3, dense = false,
}: {
  tiles: KpiTile[];
  columns?: 1 | 2 | 3 | 4 | 'auto';
  dense?: boolean;
}) {
  const navigate = useNavigate();
  if (dense) {
    return (
      <div className="flex flex-wrap items-stretch gap-x-6 gap-y-2 lg:flex-nowrap">
        {tiles.map((t) => (
          <div key={t.key} className="min-w-0 max-w-sm lg:flex-1">
            <DenseTile t={t} onDrill={navigate} />
          </div>
        ))}
      </div>
    );
  }
  const colClass = columns === 'auto' ? '[grid-template-columns:repeat(auto-fill,minmax(10.5rem,1fr))]'
    : columns === 1 ? 'grid-cols-1'
    : columns === 4 ? 'grid-cols-2 lg:grid-cols-4'
    : columns === 2 ? 'grid-cols-2 lg:grid-cols-2'
    : 'grid-cols-2 lg:grid-cols-3';
  return (
    <div className={`grid gap-2 ${colClass}`}>
      {tiles.map((t) => <TileCard key={t.key} t={t} onDrill={navigate} />)}
    </div>
  );
}

export default KpiTileGrid;
