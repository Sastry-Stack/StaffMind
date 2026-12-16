/**
 * LeadPipeline — honest two-dimension visualisation of the lead pipeline.
 *
 * The system has TWO independent dimensions per lead, and an earlier
 * draft of this component conflated them as a single sequential funnel
 * (Captured → MQL → SQL → Converted) which misled users into thinking
 * MQL and SQL are lifecycle stages. They aren't:
 *
 *   1. LIFECYCLE (linear, status column)
 *        new → attempting_contact → engaged → qualified → converted
 *        (or → disqualified at the SQL gate / close-without-conversion)
 *
 *   2. GATES (orthogonal, mql_status / sql_status columns)
 *        MQL gate: mql_status='approved'  — marketing sign-off
 *        SQL gate: sql_status='approved'  — sales qualification
 *      Both gates can fire at ANY lifecycle stage. SQL approval has
 *      the side effect of also moving status → 'qualified'; MQL
 *      approval is purely a gate flag with no lifecycle change.
 *
 * So this component renders:
 *
 *   Section 1: Lifecycle pipeline — 5 linear boxes (new → converted)
 *              plus a disqualified side-drop. Click → strict filter.
 *
 *   Section 2: Gate indicators — MQL approved count + SQL approved
 *              count (both cumulative, "anywhere in the lifecycle").
 *              Click → filter to all leads that ever passed that gate.
 *
 * Both sections expose `clear filter` semantics: clicking an active
 * filter chip clears it.
 */
import type { ReactNode } from 'react';
import { CheckCircle2, Rocket, XCircle, Sparkles, Phone, MessageCircle, Package, ShieldCheck, ShieldX, Clock } from 'lucide-react';
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip';
import type { Lead, LeadStatus } from '../lib/types';

export type LeadFilter =
  | 'all'
  | LeadStatus
  | 'mql_pending'    // ANY lead with mql_status='pending' — not yet reviewed
  | 'mql_approved'   // ANY lead with mql_status='approved' (cross-cutting)
  | 'mql_rejected'   // ANY lead with mql_status='rejected'
  | 'sql_approved'   // ANY lead with sql_status='approved' (cross-cutting)
  | 'sql_rejected';  // ANY lead with sql_status='rejected'

type StatusCfg = { label: string; pillClass: string };

/** Full-population counts from the server, keyed by chip.
 *  Optional: without it the component falls back to counting `leads`, which is
 *  only ever ONE PAGE. With 732 leads and a 200-row page cap, every chip read
 *  "200" beside a grid that said 732 — a wrong number that looked right. */
export type LeadPipelineCounts = Partial<Record<LeadFilter | LeadStatus, number>>;

type Props = {
  leads: Lead[];
  /** Server-computed counts (EntityKpisService.leads -> `pipeline`). Strongly
   *  preferred: the array is a page, the counts are the population. */
  counts?: LeadPipelineCounts;
  filter: LeadFilter;
  onFilterChange: (next: LeadFilter) => void;
  statusCfgFor: (status: LeadStatus) => StatusCfg;
  /** Compact mode — a single-row chip strip for the List view (grid-first);
   *  the full tile card stays on the Board view. Chips filter the grid below
   *  (every compact chip — stages + MQL/SQL gates — maps to a server facet). */
  compact?: boolean;
};

// The 5 lifecycle stages a lead progresses through. Disqualified is the
// terminal side-drop (rendered separately below the main row).
const LIFECYCLE: LeadStatus[] = [
  'new',
  'attempting_contact',
  'engaged',
  'qualified',
  'converted',
];

const pct = (top: number, bottom: number): number =>
  bottom > 0 ? Math.round((top / bottom) * 100) : 0;

// Unified Quick-Actions deck vocab — same shape as Pipeline.tsx DECK_TONES.
// Every deck on every page draws its colour cue from this table so light +
// dark stay visually consistent.
type LeadDeckTone = 'info' | 'warning' | 'success' | 'destructive' | 'primary' | 'chart5' | 'muted';
const DECK_TONES: Record<LeadDeckTone, {
  gradient: string; value: string; countBg: string; bar: string; ring: string;
}> = {
  info:        { gradient: 'dark:from-info/15 dark:to-info/5',               value: 'text-info',        countBg: 'bg-card dark:bg-black border border-info/40 text-info',               bar: 'bg-info',                ring: 'ring-info/40' },
  warning:     { gradient: 'dark:from-warning/15 dark:to-warning/5',         value: 'text-warning',     countBg: 'bg-card dark:bg-black border border-warning/40 text-warning',         bar: 'bg-warning',             ring: 'ring-warning/40' },
  success:     { gradient: 'dark:from-success/15 dark:to-success/5',         value: 'text-success',     countBg: 'bg-card dark:bg-black border border-success/40 text-success',         bar: 'bg-success',             ring: 'ring-success/40' },
  destructive: { gradient: 'dark:from-destructive/15 dark:to-destructive/5', value: 'text-destructive', countBg: 'bg-card dark:bg-black border border-destructive/40 text-destructive', bar: 'bg-destructive',         ring: 'ring-destructive/40' },
  primary:     { gradient: 'dark:from-primary/15 dark:to-primary/5',         value: 'text-primary',     countBg: 'bg-card dark:bg-black border border-primary/40 text-primary',         bar: 'bg-primary',             ring: 'ring-primary/40' },
  chart5:      { gradient: 'dark:from-chart-5/15 dark:to-chart-5/5',         value: 'text-chart-5',     countBg: 'bg-card dark:bg-black border border-chart-5/40 text-chart-5',         bar: 'bg-chart-5',             ring: 'ring-chart-5/40' },
  muted:       { gradient: 'dark:from-muted dark:to-muted/30',               value: 'text-muted-foreground', countBg: 'bg-card dark:bg-black border border-border text-muted-foreground', bar: 'bg-muted-foreground/40', ring: 'ring-primary/40' },
};

export const LeadPipeline = ({ leads, counts, filter, onFilterChange, statusCfgFor, compact }: Props) => {
  // `leads.length` is the PAGE. With the server count present this is the
  // population, which also makes the per-stage share percentages honest —
  // they were dividing by 200.
  const totalCount = counts?.all ?? leads.length;
  // ONE counting path: the server's number when we have it, the page as a
  // fallback. Mixing the two per-chip would show a population count next to a
  // page count and nothing would say which was which.
  const n = (key: LeadFilter | LeadStatus, fallback: () => number) =>
    counts?.[key] ?? fallback();

  const mqlPendingCount = n('mql_pending', () => leads.filter((l) => l.mqlStatus === 'pending').length);
  const mqlApprovedCount = n('mql_approved', () => leads.filter((l) => l.mqlStatus === 'approved').length);
  const mqlRejectedCount = n('mql_rejected', () => leads.filter((l) => l.mqlStatus === 'rejected').length);
  const sqlApprovedCount = n('sql_approved', () => leads.filter((l) => l.sqlStatus === 'approved').length);
  const sqlRejectedCount = n('sql_rejected', () => leads.filter((l) => l.sqlStatus === 'rejected').length);
  const disqualifiedCount = n('disqualified', () => leads.filter((l) => l.status === 'disqualified').length);

  // COMPACT — slim single-row filter strip for the List view (grid-first).
  if (compact) {
    const click = (next: LeadFilter) => onFilterChange(filter === next ? 'all' : next);
    const stageChips: Array<{ key: LeadFilter; label: string; count: number; tone: string }> = [
      { key: 'all', label: 'All', count: totalCount, tone: 'text-foreground' },
      ...LIFECYCLE.map((s) => ({
        key: s as LeadFilter,
        label: statusCfgFor(s).label,
        count: n(s, () => leads.filter((l) => l.status === s).length),
        tone: 'text-foreground',
      })),
    ];
    if (disqualifiedCount > 0) {
      stageChips.push({ key: 'disqualified', label: 'Disqualified', count: disqualifiedCount, tone: 'text-destructive' });
    }
    const gateChips: Array<{ key: LeadFilter; label: string; count: number; tone: string }> = [
      { key: 'mql_pending', label: 'MQL Pending', count: mqlPendingCount, tone: 'text-warning' },
      { key: 'mql_approved', label: 'MQL', count: mqlApprovedCount, tone: 'text-info' },
      { key: 'sql_approved', label: 'SQL', count: sqlApprovedCount, tone: 'text-success' },
    ];
    const Chip = ({ c }: { c: { key: LeadFilter; label: string; count: number; tone: string } }) => {
      const active = filter === c.key;
      return (
        <button type="button" onClick={() => click(c.key)}
          className={`inline-flex items-center gap-2 rounded-full border px-3 py-1.5 text-xs font-medium transition-colors ${
            active ? 'border-primary bg-primary/10 text-primary' : 'border-border/70 bg-card text-muted-foreground hover:bg-accent'
          }`}>
          {c.label}
          <span className={`tabular-nums font-bold ${active ? 'text-primary' : c.tone}`}>{c.count}</span>
        </button>
      );
    };
    return (
      <div className="flex flex-wrap items-center gap-2">
        {stageChips.map((c) => <Chip key={c.key} c={c} />)}
        <span className="mx-1 h-4 w-px bg-border/70" aria-hidden />
        {gateChips.map((c) => <Chip key={c.key} c={c} />)}
      </div>
    );
  }

  const handleClick = (next: LeadFilter) => {
    onFilterChange(filter === next ? 'all' : next);
  };

  const isAnyFilterActive = filter !== 'all';

  // Lifecycle box icons — read from statusCfgFor wrapper (which sources
  // its data from the admin lead_statuses_display table when available).
  // Falls back to a sensible default for the chip glyph.
  const ICON: Record<LeadStatus, ReactNode> = {
    new: <Sparkles className="h-5 w-5" />,
    attempting_contact: <Phone className="h-5 w-5" />,
    engaged: <MessageCircle className="h-5 w-5" />,
    qualified: <CheckCircle2 className="h-5 w-5" />,
    converted: <Rocket className="h-5 w-5" />,
    disqualified: <XCircle className="h-5 w-5" />,
  };

  return (
    <div className="rounded-xl border border-border bg-card p-4 shadow-card">
      <div className="mb-3 flex items-center justify-between">
        <div>
          <h3 className="text-xs font-semibold text-muted-foreground">LEAD PIPELINE</h3>
          <p className="text-xs text-muted-foreground/70 mt-0.5">
            Top row: lifecycle flow · Bottom row: marketing/sales gates · click to filter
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

      {/* SECTION 1 — Lifecycle pipeline (linear).
          Leads with the "Total" deck as the entry point (click = show all),
          then the 5 lifecycle stages in order. Decks share the unified
          Quick-Actions vocabulary: icon top-left, count pill top-right,
          bold tone label, muted description, hairline share bar, and a
          large faded corner glyph. */}
      <div className="flex items-stretch gap-2 overflow-x-auto overflow-y-visible px-0.5 pt-2 pb-1">
        {/* Total / entry-point deck (muted tone — "baseline, not a state"). */}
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
                <p className={`text-xs font-semibold leading-tight ${tone.value}`}>Total Leads</p>
                <p className="mt-0.5 text-xs text-muted-foreground tabular-nums">All lifecycle stages</p>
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
          const count = n(stage, () => leads.filter((l) => l.status === stage).length);
          const isActive = filter === stage;
          const cfg = statusCfgFor(stage);
          // Per-lifecycle-stage tone. Lifecycle stages map into the shared
          // Quick-Actions tone palette so LeadPipeline decks read the same
          // as decks on other pages.
          const stageToneKey: Record<LeadStatus, LeadDeckTone> = {
            new: 'primary',
            attempting_contact: 'info',
            engaged: 'warning',
            qualified: 'success',
            converted: 'chart5',
            disqualified: 'destructive',
          };
          const tone = DECK_TONES[stageToneKey[stage]];
          const pctShare = totalCount > 0 ? (count / totalCount) * 100 : 0;

          return (
            <div key={stage} className="flex items-center gap-2 flex-1 min-w-[140px]">
              <button
                onClick={() => handleClick(stage)}
                className={`group relative overflow-hidden flex-1 rounded-xl border-2 bg-card dark:bg-gradient-to-br ${tone.gradient} p-3.5 text-left shadow-md transition-all duration-200 hover:-translate-y-0.5 hover:shadow-glow hover:border-primary/40 active:translate-y-0 ${
                  isActive
                    ? `border-primary ring-2 ${tone.ring} -translate-y-0.5 shadow-glow`
                    : 'border-foreground/15 dark:border-border'
                }`}
              >
                {/* Header row: icon on the left, count pill on the right. */}
                <div className="mb-2 flex items-center justify-between">
                  <span className={`${tone.value} transition-transform group-hover:scale-110`}>
                    {ICON[stage]}
                  </span>
                  <span className={`inline-flex min-w-[2.75rem] items-center justify-center rounded-full px-3 py-1 text-base font-bold tabular-nums leading-none ${tone.countBg}`}>
                    {count}
                  </span>
                </div>
                {/* Label + description — Quick-Actions style. */}
                <p className={`text-xs font-semibold leading-tight ${tone.value}`}>{cfg.label}</p>
                <p className="mt-0.5 text-xs text-muted-foreground tabular-nums">
                  {totalCount > 0 ? `${Math.round(pctShare)}% of pipeline` : 'No leads'}
                </p>
                {/* Hairline share bar. */}
                <div className="mt-2 h-0.5 w-full overflow-hidden rounded-full bg-secondary/50">
                  <div
                    className={`h-full ${tone.bar} transition-[width] duration-500`}
                    style={{ width: `${Math.max(0, Math.min(100, pctShare))}%` }}
                  />
                </div>
                {/* Faded corner glyph. */}
                <span className="pointer-events-none absolute -right-2 -bottom-2 opacity-[0.06] transition-opacity group-hover:opacity-[0.12] select-none [&>svg]:h-16 [&>svg]:w-16">
                  {ICON[stage]}
                </span>
              </button>
              {i < LIFECYCLE.length - 1 && (
                <span className="shrink-0 text-muted-foreground text-sm">→</span>
              )}
            </div>
          );
        })}
      </div>

      {/* Disqualified side-drop — not a lifecycle stage in the linear flow.
          Rendered as a proper bordered chip in the destructive colour family
          (was a muted text link that disappeared into the card background). */}
      {disqualifiedCount > 0 && (
        <button
          onClick={() => handleClick('disqualified')}
          className={`mt-3 inline-flex items-center gap-2 rounded-md border px-3 py-1.5 text-xs font-semibold transition-all hover:-translate-y-0.5 ${
            filter === 'disqualified'
              ? 'border-destructive bg-destructive/15 text-destructive ring-2 ring-destructive/30 -translate-y-0.5'
              : 'border-destructive/40 bg-destructive/5 text-destructive hover:bg-destructive/10 hover:border-destructive/70'
          }`}
        >
          <span className="text-base leading-none">↘</span>
          <span>
            {disqualifiedCount} lead{disqualifiedCount === 1 ? '' : 's'} dropped to Disqualified
          </span>
        </button>
      )}

      {/* SECTION 2 — Qualification gates (orthogonal to lifecycle).
          Cumulative counts across all lifecycle stages. Clicking filters
          to "any lead where this gate is in this state" regardless of
          where the lead is in the lifecycle. */}
      <div className="mt-4 border-t border-border pt-3">
        <p className="mb-2 text-xs uppercase tracking-wide text-muted-foreground">
          Qualification gates · cross-cutting · {pct(mqlApprovedCount, totalCount)}% MQL'd · {pct(sqlApprovedCount, totalCount)}% SQL'd
        </p>
        {/* Inline note explaining why rejected counts ≠ disqualified count.
            Most users won't read it but it's there when they do. */}
        <p className="mb-2 text-xs text-muted-foreground/80 italic">
          Gates are independent of lifecycle: <strong className="font-medium">MQL Rejected</strong> alone keeps a
          lead in its current stage; only <strong className="font-medium">SQL Rejected</strong> moves it to
          Disqualified. Hover any tile for details.
        </p>
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
          {[
            { key: 'mql_pending' as LeadFilter, label: 'MQL Pending', sub: 'Awaiting marketing review', count: mqlPendingCount, tone: 'warning' as LeadDeckTone, icon: <Clock className="h-5 w-5" />, tip: 'Leads with mql_status="pending" — nobody in marketing has decided this gate yet. These are the ones waiting on a marketing_lead\'s Approve/Reject.' },
            { key: 'mql_approved' as LeadFilter, label: 'MQL Approved', sub: 'Marketing sign-off',  count: mqlApprovedCount, tone: 'info' as LeadDeckTone,        icon: <ShieldCheck className="h-5 w-5" />, tip: 'Leads with mql_status="approved" — marketing has reviewed and passed them through, regardless of where they are in the lifecycle (active or already converted).' },
            { key: 'sql_approved' as LeadFilter, label: 'SQL Approved', sub: 'Sales qualification', count: sqlApprovedCount, tone: 'success' as LeadDeckTone,     icon: <CheckCircle2 className="h-5 w-5" />, tip: 'Leads with sql_status="approved" — sales has qualified them. Includes leads still at Qualified stage AND those already Converted.' },
            { key: 'mql_rejected' as LeadFilter, label: 'MQL Rejected', sub: 'Marketing rejected',  count: mqlRejectedCount, tone: 'destructive' as LeadDeckTone, icon: <ShieldX className="h-5 w-5" />, tip: 'Leads with mql_status="rejected" — marketing said no. Note: MQL rejection alone does NOT disqualify the lead; the rep can still pick it up. The lead is only marked Disqualified if sales also rejects.' },
            { key: 'sql_rejected' as LeadFilter, label: 'SQL Rejected', sub: 'Sales rejected',      count: sqlRejectedCount, tone: 'destructive' as LeadDeckTone, icon: <XCircle className="h-5 w-5" />, tip: 'Leads with sql_status="rejected" — sales rejected after qualification call. SQL rejection automatically sets lifecycle status to Disqualified, so these leads also appear in the "dropped to Disqualified" callout above.' },
          ].map((tile) => {
            const isActive = filter === tile.key;
            const tone = DECK_TONES[tile.tone];
            const pctShare = totalCount > 0 ? (tile.count / totalCount) * 100 : 0;

            return (
              <Tooltip key={tile.key}>
                <TooltipTrigger asChild>
                  <button
                    onClick={() => handleClick(tile.key)}
                    className={`group relative overflow-hidden rounded-xl border-2 bg-card dark:bg-gradient-to-br ${tone.gradient} p-3.5 text-left shadow-md transition-all duration-200 hover:-translate-y-0.5 hover:shadow-glow hover:border-primary/40 active:translate-y-0 ${
                      isActive
                        ? `border-primary ring-2 ${tone.ring} -translate-y-0.5 shadow-glow`
                        : 'border-foreground/15 dark:border-border'
                    }`}
                  >
                    <div className="mb-2 flex items-center justify-between">
                      <span className={`${tone.value} transition-transform group-hover:scale-110`}>
                        {tile.icon}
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
                    <span className="pointer-events-none absolute -right-2 -bottom-2 opacity-[0.06] transition-opacity group-hover:opacity-[0.12] select-none [&>svg]:h-16 [&>svg]:w-16">
                      {tile.icon}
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
