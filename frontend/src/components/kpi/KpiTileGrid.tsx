/**
 * KpiTileGrid — the ONE canonical KPI-tile renderer (rule 12).
 *
 * Renders a list of KpiTiles as MetricCards with value formatting, tone, the
 * up/down delta chip, and a drill-through. Used by the Today KPI strip.
 */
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
  // Today (revenue)
  attainment: Target, gap: Scale, coverage: Layers,
  booked: TrendingUp, weighted_pipeline: BarChart3, won: CircleDollarSign,
  qualified_leads: UserCheck, new_leads: Inbox,
  handoffs_pending: PackageCheck, actuals_fresh: Clock,
  // Entity funnel-complement insights
  open_opps: Layers, won_period: Trophy, win_rate: Percent, closing_soon: CalendarClock,
  open_leads: Inbox, new_period: UserPlus, conversion_rate: Percent,
};

/** Trailing "this week|month|quarter|year" on a tile label.
 *
 *  The API builds labels as `Won {this quarter}` (entity_kpis_service), so a
 *  four-tile row states the period FOUR times while the period selector sitting
 *  right beside it states it once. In the single-line layout that redundancy is
 *  what pushed real content off the edge: "WON THIS QUARTER" is ~90px of which
 *  ~70px is a word the user already read.
 *
 *  Stripped for DISPLAY only — the untouched label stays in the tooltip and the
 *  accessible name, so nothing is actually lost. Only the dense layout does
 *  this; the tall cards have the room. */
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

/** Value-first tile: a tinted icon chip, then the NUMBER as the largest thing
 *  on the row, then the label + delta + evidence stacked beside it.
 *
 *  Two rounds of feedback shaped this. First the tall MetricCards owned the
 *  screen while the grid — the reason the page exists — sat below the fold.
 *  Then the compact replacement went too far the other way: a grey icon and a
 *  text-sm value read as a toolbar, and nobody looked at the numbers. This
 *  keeps the small footprint (~60px vs ~170px) but restores the design
 *  system's own emphasis: tone-tinted chip + real numeric hierarchy, exactly
 *  what MetricCard does, laid out horizontally instead of stacked.
 */
// A <button> is inline-block — content-sized. Measured at 1600px, the drillable
// tiles rendered 315px and 392px inside 384px wrappers (one short of its box, the
// other spilling 8px past it) and 55px vs 51px tall, so their bottom edges did not
// line up. h-full w-full on both the interactive wrapper and the card fixes it.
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
      {/* The VALUE is the largest thing on the row — that is the whole point of
          this layout. tabular-nums keeps digits from shifting as they change.
          Borderless by design: a KPI is a number to read, not a card to
          notice — the tone colour alone is enough of an anchor. */}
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
        {/* Evidence line: truncated, never dropped. A KPI without its basis is
            the bare-number pattern the constitution forbids. */}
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
  /** Single-line tiles — for list pages, where the grid is the main event. */
  dense?: boolean;
}) {
  const navigate = useNavigate();
  if (dense) {
    // ONE line on desktop, whatever the labels say. Three constraints together:
    //
    //  * lg:flex-nowrap — tiles must not stack. A long custom range ("Jan 28,
    //    2022 – Jul 28, 2026") widened the left-hand group enough that the
    //    natural tile widths no longer fitted, and the second tile dropped to a
    //    second row. Below lg they still wrap, because a phone has no width to
    //    give.
    //  * flex-1 min-w-0 — a tile may shrink BELOW its content and let the
    //    evidence line truncate (it already has a title), rather than forcing
    //    the row to break.
    //  * max-w-sm — but never stretch wide on a big screen, which is what made
    //    the strip read as two mostly-empty boxes.
    return (
      <div className="flex flex-wrap items-stretch gap-x-6 gap-y-2 lg:flex-nowrap">
        {tiles.map((t) => (
          // lg:flex-1 is already `flex: 1 1 0%` — each tile starts from zero
          // width and shares the row, instead of claiming its content width and
          // pushing the last one off the edge. min-w-0 keeps the evidence line
          // truncatable so the ROW itself can never break.
          <div key={t.key} className="min-w-0 max-w-sm lg:flex-1">
            <DenseTile t={t} onDrill={navigate} />
          </div>
        ))}
      </div>
    );
  }
  // 'auto' → tiles free-float and pack by the actual width they have (2-up on a
  // laptop, more as it widens) — used in the cockpit rail so a widget stays
  // compact and everything is visible without a tall scroll.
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
