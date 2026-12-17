import type { ReactNode } from 'react';
import { STAGE_LABEL_SHORT } from '@/lib/opportunityStages';
import { Trophy, XCircle, Flame, Target, AlertTriangle, Search, Wrench, FileText, Handshake, Package, Clock } from 'lucide-react';
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip';
import type { Opportunity } from '@/lib/types';

export type OpportunityFilter =
  | 'all'
  | OppStage
  | 'hot'
  | 'high_prob'
  | 'stale'
  | 'at_risk';

type OppStage =
  | 'qualifying'
  | 'developing'
  | 'proposing'
  | 'closing'
  | 'closed_won'
  | 'closed_lost';

const LIFECYCLE: OppStage[] = ['qualifying', 'developing', 'proposing', 'closing'];

const STAGE_LABEL: Record<string, string> = {
  ...STAGE_LABEL_SHORT,
};

const STAGE_ICON: Record<OppStage, ReactNode> = {
  qualifying: <Search className="h-5 w-5" />,
  developing: <Wrench className="h-5 w-5" />,
  proposing: <FileText className="h-5 w-5" />,
  closing: <Handshake className="h-5 w-5" />,
  closed_won: <Trophy className="h-5 w-5" />,
  closed_lost: <XCircle className="h-5 w-5" />,
};

type OppDeckTone = 'primary' | 'info' | 'warning' | 'success' | 'green' | 'destructive' | 'muted';
const DECK_TONES: Record<OppDeckTone, {
  gradient: string; value: string; countBg: string; bar: string; ring: string;
}> = {
  primary:     { gradient: 'dark:from-primary/15 dark:to-primary/5',         value: 'text-primary',          countBg: 'bg-card dark:bg-black border border-primary/40 text-primary',         bar: 'bg-primary',             ring: 'ring-primary/40' },
  info:        { gradient: 'dark:from-info/15 dark:to-info/5',               value: 'text-info',             countBg: 'bg-card dark:bg-black border border-info/40 text-info',               bar: 'bg-info',                ring: 'ring-info/40' },
  warning:     { gradient: 'dark:from-warning/15 dark:to-warning/5',         value: 'text-warning',          countBg: 'bg-card dark:bg-black border border-warning/40 text-warning',         bar: 'bg-warning',             ring: 'ring-warning/40' },
  success:     { gradient: 'dark:from-success/15 dark:to-success/5',         value: 'text-success',          countBg: 'bg-card dark:bg-black border border-success/40 text-success',         bar: 'bg-success',             ring: 'ring-success/40' },
  green:       { gradient: 'dark:from-green-600/15 dark:to-green-600/5',     value: 'text-green-600',        countBg: 'bg-card dark:bg-black border border-green-600/40 text-green-600',     bar: 'bg-green-600',           ring: 'ring-green-600/40' },
  destructive: { gradient: 'dark:from-destructive/15 dark:to-destructive/5', value: 'text-destructive',      countBg: 'bg-card dark:bg-black border border-destructive/40 text-destructive', bar: 'bg-destructive',         ring: 'ring-destructive/40' },
  muted:       { gradient: 'dark:from-muted dark:to-muted/30',               value: 'text-muted-foreground', countBg: 'bg-card dark:bg-black border border-border text-muted-foreground',   bar: 'bg-muted-foreground/40', ring: 'ring-primary/40' },
};

const STAGE_TONE: Record<OppStage, OppDeckTone> = {
  qualifying:  'primary',
  developing:  'info',
  proposing:   'warning',
  closing:     'success',
  closed_won:  'green',
  closed_lost: 'destructive',
};

const pct = (top: number, bottom: number): number =>
  bottom > 0 ? Math.round((top / bottom) * 100) : 0;

export type OppPipelineCounts = {
  all?: number;
  won?: number;
  lost?: number;
  hot?: number;
  high_prob?: number;
  open_stages?: Record<string, number>;
};

type Props = {
  counts?: OppPipelineCounts;
  opps: Opportunity[];
  filter: OpportunityFilter;
  onFilterChange: (next: OpportunityFilter) => void;
  atRiskIds?: Set<string>;
  compact?: boolean;
};

export const OpportunityPipeline = ({
  opps, counts, filter, onFilterChange, atRiskIds, compact,
}: Props) => {
  const n = (key: keyof NonNullable<Props['counts']>, fallback: () => number) => {
    const v = counts?.[key];
    return typeof v === 'number' ? v : fallback();
  };
  const stageN = (stage: string, fallback: () => number) => {
    const v = counts?.open_stages?.[stage];
    return typeof v === 'number' ? v : fallback();
  };

  const totalCount = n('all', () => opps.length);
  const hotCount = n('hot', () => opps.filter((o) => isHot(o)).length);
  const highProbCount = n('high_prob',
    () => opps.filter((o) => o.probability >= 70 && !isTerminal(o)).length);
  const staleCount = opps.filter((o) => o.daysInStage > 14 && !isTerminal(o)).length;
  const atRiskCount = atRiskIds ? opps.filter((o) => atRiskIds.has(o.id)).length : 0;

  const wonCount = n('won', () => opps.filter((o) => o.stage === 'closed_won').length);
  const lostCount = n('lost', () => opps.filter((o) => o.stage === 'closed_lost').length);

  const click = (next: OpportunityFilter) => {
    onFilterChange(filter === next ? 'all' : next);
  };

  const isAnyFilterActive = filter !== 'all';

  if (compact) {
    const stageChips: Array<{ key: OpportunityFilter; label: string; count: number; tone: string }> = [
      { key: 'all', label: 'All', count: totalCount, tone: 'text-foreground' },
      ...LIFECYCLE.map((s) => ({
        key: s as OpportunityFilter,
        label: s.charAt(0).toUpperCase() + s.slice(1),
        count: stageN(s, () => opps.filter((o) => o.stage === s).length),
        tone: 'text-foreground',
      })),
      { key: 'closed_won', label: 'Won', count: wonCount, tone: 'text-success' },
      { key: 'closed_lost', label: 'Lost', count: lostCount, tone: 'text-destructive' },
    ];
    const signalChips: Array<{ key: OpportunityFilter; label: string; count: number; tone: string }> = [
      { key: 'hot', label: 'Hot', count: hotCount, tone: 'text-destructive' },
    ];
    const Chip = ({ c }: { c: { key: OpportunityFilter; label: string; count: number; tone: string } }) => {
      const active = filter === c.key;
      return (
        <button type="button" onClick={() => click(c.key)}
          className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs font-medium transition-colors ${
            active ? 'border-primary bg-primary/10 text-primary' : 'border-border bg-card text-muted-foreground hover:bg-accent'
          }`}>
          {c.label}
          <span className={`tabular-nums font-bold ${active ? 'text-primary' : c.tone}`}>{c.count}</span>
        </button>
      );
    };
    return (
      <div className="flex flex-wrap items-center gap-1.5">
        {stageChips.map((c) => <Chip key={c.key} c={c} />)}
        <span className="mx-1 h-4 w-px bg-border" aria-hidden />
        {signalChips.map((c) => <Chip key={c.key} c={c} />)}
      </div>
    );
  }

  return (
    <div className="rounded-xl border border-border bg-card p-4 shadow-card">
      <div className="mb-3 flex items-center justify-between">
        <div>
          <h3 className="text-xs font-semibold text-muted-foreground">DEAL PIPELINE</h3>
          <p className="text-xs text-muted-foreground/70 mt-0.5">
            Top row: stage flow · Bottom row: cross-cutting signals · click to filter
          </p>
        </div>
        {isAnyFilterActive && (
          <button
            onClick={() => onFilterChange('all')}
            className="text-xs uppercase tracking-wide text-primary hover:underline"
          >
            Clear filter
          </button>
        )}
      </div>

      <div className="flex items-stretch gap-2 overflow-x-auto overflow-y-visible px-0.5 pt-2 pb-1">
        {(() => {
          const tone = DECK_TONES.muted;
          const isActive = filter === 'all';
          return (
            <div className="flex items-center gap-2 flex-1 min-w-[140px]">
              <button
                onClick={() => onFilterChange('all')}
                className={`group relative overflow-hidden flex-1 rounded-xl border-2 bg-card dark:bg-gradient-to-br ${tone.gradient} p-3.5 text-left shadow-md transition-all duration-200 hover:-translate-y-0.5 hover:shadow-glow hover:border-primary/40 active:translate-y-0 ${
                  isActive
                    ? `border-primary ring-2 ${tone.ring} -translate-y-0.5 shadow-glow`
                    : 'border-foreground/15 dark:border-border'
                }`}
              >
                <div className="mb-2 flex items-center justify-between">
                  <span className={`${tone.value} transition-transform group-hover:scale-110`}>
                    <Package className="h-5 w-5" />
                  </span>
                  <span className={`inline-flex min-w-[2.75rem] items-center justify-center rounded-full px-3 py-1 text-base font-bold tabular-nums leading-none ${tone.countBg}`}>
                    {totalCount}
                  </span>
                </div>
                <p className={`text-xs font-semibold leading-tight ${tone.value}`}>Total Deals</p>
                <p className="mt-0.5 text-xs text-muted-foreground tabular-nums">All stages</p>
                <div className="mt-2 h-0.5 w-full overflow-hidden rounded-full bg-secondary/50">
                  <div className={`h-full ${tone.bar} transition-[width] duration-500`} style={{ width: '100%' }} />
                </div>
                <span className="pointer-events-none absolute -right-2 -bottom-2 opacity-[0.06] transition-opacity group-hover:opacity-[0.12] select-none [&>svg]:h-16 [&>svg]:w-16">
                  <Package />
                </span>
              </button>
              <span className="shrink-0 text-muted-foreground text-sm">→</span>
            </div>
          );
        })()}

        {LIFECYCLE.map((stage, i) => {
          const count = stageN(stage, () => opps.filter((o) => o.stage === stage).length);
          const isActive = filter === stage;
          const tone = DECK_TONES[STAGE_TONE[stage]];
          const pctShare = totalCount > 0 ? (count / totalCount) * 100 : 0;
          return (
            <div key={stage} className="flex items-center gap-2 flex-1 min-w-[140px]">
              <button
                onClick={() => click(stage)}
                className={`group relative overflow-hidden flex-1 rounded-xl border-2 bg-card dark:bg-gradient-to-br ${tone.gradient} p-3.5 text-left shadow-md transition-all duration-200 hover:-translate-y-0.5 hover:shadow-glow hover:border-primary/40 active:translate-y-0 ${
                  isActive
                    ? `border-primary ring-2 ${tone.ring} -translate-y-0.5 shadow-glow`
                    : 'border-foreground/15 dark:border-border'
                }`}
              >
                <div className="mb-2 flex items-center justify-between">
                  <span className={`${tone.value} transition-transform group-hover:scale-110`}>
                    {STAGE_ICON[stage]}
                  </span>
                  <span className={`inline-flex min-w-[2.75rem] items-center justify-center rounded-full px-3 py-1 text-base font-bold tabular-nums leading-none ${tone.countBg}`}>
                    {count}
                  </span>
                </div>
                <p className={`text-xs font-semibold leading-tight ${tone.value}`}>{STAGE_LABEL[stage]}</p>
                <p className="mt-0.5 text-xs text-muted-foreground tabular-nums">
                  {totalCount > 0 ? `${Math.round(pctShare)}% of pipeline` : 'No deals'}
                </p>
                <div className="mt-2 h-0.5 w-full overflow-hidden rounded-full bg-secondary/50">
                  <div
                    className={`h-full ${tone.bar} transition-[width] duration-500`}
                    style={{ width: `${Math.max(0, Math.min(100, pctShare))}%` }}
                  />
                </div>
                <span className="pointer-events-none absolute -right-2 -bottom-2 opacity-[0.06] transition-opacity group-hover:opacity-[0.12] select-none [&>svg]:h-16 [&>svg]:w-16">
                  {STAGE_ICON[stage]}
                </span>
              </button>
              {i < LIFECYCLE.length - 1 && (
                <span className="shrink-0 text-muted-foreground text-sm">→</span>
              )}
            </div>
          );
        })}
      </div>

      <div className="mt-3 grid grid-cols-2 gap-2">
        {[
          { key: 'closed_won' as OpportunityFilter, label: 'Closed Won',  count: wonCount,  tone: 'green' as OppDeckTone,       icon: <Trophy className="h-5 w-5" /> },
          { key: 'closed_lost' as OpportunityFilter, label: 'Closed Lost', count: lostCount, tone: 'destructive' as OppDeckTone, icon: <XCircle className="h-5 w-5" /> },
        ].map((deck) => {
          const tone = DECK_TONES[deck.tone];
          const isActive = filter === deck.key;
          const pctShare = totalCount > 0 ? (deck.count / totalCount) * 100 : 0;
          return (
            <button
              key={deck.key}
              onClick={() => click(deck.key)}
              className={`group relative overflow-hidden rounded-xl border-2 bg-card dark:bg-gradient-to-br ${tone.gradient} p-3.5 text-left shadow-md transition-all duration-200 hover:-translate-y-0.5 hover:shadow-glow hover:border-primary/40 active:translate-y-0 ${
                isActive
                  ? `border-primary ring-2 ${tone.ring} -translate-y-0.5 shadow-glow`
                  : 'border-foreground/15 dark:border-border'
              }`}
            >
              <div className="mb-2 flex items-center justify-between">
                <span className={`${tone.value} transition-transform group-hover:scale-110`}>
                  {deck.icon}
                </span>
                <span className={`inline-flex min-w-[2.75rem] items-center justify-center rounded-full px-3 py-1 text-base font-bold tabular-nums leading-none ${tone.countBg}`}>
                  {deck.count}
                </span>
              </div>
              <p className={`text-xs font-semibold leading-tight ${tone.value}`}>{deck.label}</p>
              <p className="mt-0.5 text-xs text-muted-foreground tabular-nums">
                {totalCount > 0 ? `${Math.round(pctShare)}% of pipeline` : 'No deals'}
              </p>
              <div className="mt-2 h-0.5 w-full overflow-hidden rounded-full bg-secondary/50">
                <div
                  className={`h-full ${tone.bar} transition-[width] duration-500`}
                  style={{ width: `${Math.max(0, Math.min(100, pctShare))}%` }}
                />
              </div>
              <span className="pointer-events-none absolute -right-2 -bottom-2 opacity-[0.06] transition-opacity group-hover:opacity-[0.12] select-none [&>svg]:h-16 [&>svg]:w-16">
                {deck.icon}
              </span>
            </button>
          );
        })}
      </div>

      <div className="mt-4 border-t border-border pt-3">
        <p className="mb-2 text-xs uppercase tracking-wide text-muted-foreground">
          Signals · cross-cutting · {pct(hotCount, totalCount)}% hot · {pct(staleCount, totalCount)}% stale
        </p>
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
          {[
            {
              key: 'hot' as OpportunityFilter,
              label: 'Hot Heat',
              sub: 'heat = hot',
              count: hotCount,
              tone: 'destructive' as const,
              icon: <Flame className="h-4 w-4" />,
              tip: 'Opportunities with heat="hot" (real backend field). Reps mark a deal hot when the buyer is actively engaged.',
            },
            {
              key: 'high_prob' as OpportunityFilter,
              label: 'High Probability',
              sub: '≥ 70%',
              count: highProbCount,
              tone: 'success' as const,
              icon: <Target className="h-4 w-4" />,
              tip: 'Active deals (not closed) with probability_pct ≥ 70%. These deals are the most likely to close on time.',
            },
            {
              key: 'stale' as OpportunityFilter,
              label: 'Stale',
              sub: '> 14d in stage',
              count: staleCount,
              tone: 'warning' as const,
              icon: <Clock className="h-4 w-4" />,
              tip: 'Active deals where days_in_stage > 14. Approaching comatose threshold — log activity or advance the stage.',
            },
            {
              key: 'at_risk' as OpportunityFilter,
              label: 'At-Risk',
              sub: 'agent-flagged',
              count: atRiskCount,
              tone: 'destructive' as const,
              icon: <AlertTriangle className="h-4 w-4" />,
              tip: 'Flagged by the AT-RISK agent (from /reports/sales-leader-dashboard). Heat string + agent reasoning live on the leadership dashboard today; per-deal reasoning endpoint TBD.',
            },
          ].map((tile) => {
            const isActive = filter === tile.key;
            const tone = DECK_TONES[tile.tone];
            const pctShare = totalCount > 0 ? (tile.count / totalCount) * 100 : 0;
            const iconAtSize = (
              <span className="[&>svg]:h-5 [&>svg]:w-5">{tile.icon}</span>
            );
            const fadedIcon = (
              <span className="[&>svg]:h-16 [&>svg]:w-16">{tile.icon}</span>
            );
            return (
              <Tooltip key={tile.key}>
                <TooltipTrigger asChild>
                  <button
                    onClick={() => click(tile.key)}
                    className={`group relative overflow-hidden rounded-xl border-2 bg-card dark:bg-gradient-to-br ${tone.gradient} p-3.5 text-left shadow-md transition-all duration-200 hover:-translate-y-0.5 hover:shadow-glow hover:border-primary/40 active:translate-y-0 ${
                      isActive
                        ? `border-primary ring-2 ${tone.ring} -translate-y-0.5 shadow-glow`
                        : 'border-foreground/15 dark:border-border'
                    }`}
                  >
                    <div className="mb-2 flex items-center justify-between">
                      <span className={`${tone.value} transition-transform group-hover:scale-110`}>
                        {iconAtSize}
                      </span>
                      <span className={`inline-flex min-w-[2.75rem] items-center justify-center rounded-full px-3 py-1 text-base font-bold tabular-nums leading-none ${tone.countBg}`}>
                        {tile.count}
                      </span>
                    </div>
                    <p className={`text-xs font-semibold leading-tight ${tone.value}`}>{tile.label}</p>
                    <p className="mt-0.5 text-xs text-muted-foreground tabular-nums">
                      {tile.sub} · {pct(tile.count, totalCount)}%
                    </p>
                    <div className="mt-2 h-0.5 w-full overflow-hidden rounded-full bg-secondary/50">
                      <div
                        className={`h-full ${tone.bar} transition-[width] duration-500`}
                        style={{ width: `${Math.max(0, Math.min(100, pctShare))}%` }}
                      />
                    </div>
                    <span className={`pointer-events-none absolute -right-2 -bottom-2 opacity-[0.06] transition-opacity group-hover:opacity-[0.12] select-none ${tone.value}`}>
                      {fadedIcon}
                    </span>
                  </button>
                </TooltipTrigger>
                <TooltipContent side="bottom" className="max-w-xs text-xs leading-relaxed">
                  {tile.tip}
                </TooltipContent>
              </Tooltip>
            );
          })}
        </div>
      </div>
    </div>
  );
};


const isHot = (o: Opportunity): boolean => {
  return o.heat === 'hot' && !isTerminal(o);
};

const isTerminal = (o: Opportunity): boolean =>
  o.stage === 'closed_won' || o.stage === 'closed_lost';

export default OpportunityPipeline;
