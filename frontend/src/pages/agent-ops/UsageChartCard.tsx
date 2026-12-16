/**
 * UsageChartCard — ONE card: a metric over time, its own period filter, and a
 * link to the detail behind it. Used twice on the Overview (runs, model cost),
 * so the two are the same component with different data, not two hand-built
 * cards that will drift apart (rule 12).
 *
 * Each card fetches its OWN series, because each card owns its OWN period. That
 * is the point of separate filters: changing the runs window must not refetch or
 * rescope the cost chart. It also means one card's failure is its own — a broken
 * cost read does not blank the runs chart.
 *
 * Why the period buttons stop at 30 days and there is no overflow dropdown:
 * "More" here means "go see everything", not "more ranges". Two controls both
 * labelled More on one card is a coin toss for the reader. The card is a glance;
 * the Activity page it links to carries the full range picker, so the longer
 * windows are one click away rather than gone.
 *
 * Both cards link to the SAME page, deliberately. `/agent-ops/activity` is the
 * per-run feed AND it carries a cost column, so it really is where you find all
 * the runs and what each one cost. There is no separate costs page, and this is
 * not the place to invent one — the link labels differ because what you are
 * going there to read differs.
 */
import { Link } from 'react-router-dom';
import { ArrowRight } from 'lucide-react';
import {
  Bar, BarChart, Line, LineChart, XAxis, YAxis, CartesianGrid, Tooltip,
  ResponsiveContainer,
} from 'recharts';

import { InfoHint } from '@/components/enterprise/InfoHint';
import { useRemoteData } from '@/lib/api/useRemoteData';
import { RemoteBoundary } from '@/lib/api/RemoteBoundary';
import { Agents, type AgentUsageSeries } from '@/lib/api/endpoints';
import { getUserTimeZone } from '@/lib/format';
import { windowLabelFor } from './shared';

const tooltipStyle = {
  background: 'hsl(var(--card))',
  border: '1px solid hsl(var(--border))',
  borderRadius: '8px',
  fontSize: '12px',
};

/** Periods offered on a card. Deliberately short — see the header comment. */
const CARD_RANGES = [
  { label: '1d', days: 1 },
  { label: '7d', days: 7 },
  { label: '15d', days: 15 },
  { label: '30d', days: 30 },
] as const;

const tick = (iso: string, bucket: 'hour' | 'day'): string =>
  new Date(iso).toLocaleString(undefined, {
    timeZone: getUserTimeZone(),
    ...(bucket === 'hour' ? { hour: 'numeric' } : { month: 'short', day: 'numeric' }),
  });

const fullLabel = (iso: string, bucket: 'hour' | 'day'): string =>
  new Date(iso).toLocaleString(undefined, {
    timeZone: getUserTimeZone(),
    month: 'short', day: 'numeric',
    ...(bucket === 'hour' ? { hour: 'numeric' } : {}),
  });

export type UsageMetric = 'runs' | 'cost';

export interface UsageChartCardProps {
  metric: UsageMetric;
  title: string;
  /** Hover explanation of how the total is built. */
  info: React.ReactNode;
  windowDays: number;
  onWindowChange: (d: number) => void;
  /** Where "More" goes, and what the link says. */
  moreHref: string;
  moreLabel: string;
  'data-testid'?: string;
}

export const UsageChartCard = ({
  metric, title, info, windowDays, onWindowChange, moreHref, moreLabel,
  'data-testid': testId,
}: UsageChartCardProps) => {
  const state = useRemoteData<AgentUsageSeries>(
    ['agent-ops', 'usage-series', metric, windowDays],
    () => Agents.usageSeries(windowDays) as Promise<AgentUsageSeries>,
    { isEmpty: () => false },
  );
  const windowLabel = windowLabelFor(windowDays);

  return (
    <section
      data-testid={testId}
      className="flex flex-col rounded-xl border border-border bg-card p-5 shadow-card"
    >
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-1.5">
          <h3 className="text-base font-semibold">{title}</h3>
          <InfoHint contentClassName="max-w-72">{info}</InfoHint>
        </div>
        {/* This card's own period. Independent of the other card's. */}
        <div className="inline-flex rounded-lg border border-border bg-background p-0.5">
          {CARD_RANGES.map((r) => {
            const active = windowDays === r.days;
            return (
              <button
                key={r.days}
                type="button"
                aria-pressed={active}
                onClick={() => onWindowChange(r.days)}
                className={`rounded-md px-2 py-1 text-xs font-medium transition-colors ${
                  active
                    ? 'bg-primary text-primary-foreground'
                    : 'text-muted-foreground hover:bg-accent hover:text-foreground'
                }`}
              >
                {r.label}
              </button>
            );
          })}
        </div>
      </div>

      <RemoteBoundary state={state} loadingRows={3} emptyTitle="" emptyMessage="">
        {(series) => (
          <>
            <div className="mb-3 flex items-baseline justify-between gap-2">
              <span className="text-2xl font-semibold tabular-nums">
                {metric === 'runs'
                  ? series.total_runs.toLocaleString()
                  // Three decimals: one run is often a fraction of a cent, so
                  // $0.00 would be less true than $0.003.
                  : `$${Number(series.total_cost_usd).toFixed(3)}`}
              </span>
              <span className="text-xs text-muted-foreground">
                {series.bucket === 'hour' ? 'by hour' : 'by day'} · {windowLabel}
              </span>
            </div>

            {series.total_runs === 0 ? (
              // An absence, said in words. An empty grid reads as a chart that
              // failed to load.
              <p className="py-10 text-center text-sm text-muted-foreground">
                No runs in the {windowLabel}.
                <br />
                <span className="text-xs">Pick a longer period, or check back later.</span>
              </p>
            ) : (
              <ResponsiveContainer width="100%" height={190}>
                {metric === 'runs' ? (
                  <BarChart
                    data={series.points.map((p) => ({ ...p, label: tick(p.ts, series.bucket) }))}
                    margin={{ top: 4, right: 4, bottom: 0, left: -20 }}
                  >
                    <CartesianGrid strokeDasharray="3 3" stroke="hsl(var(--border))" vertical={false} />
                    <XAxis dataKey="label" tick={{ fontSize: 11 }} stroke="hsl(var(--muted-foreground))" interval="preserveStartEnd" minTickGap={28} />
                    <YAxis tick={{ fontSize: 11 }} stroke="hsl(var(--muted-foreground))" allowDecimals={false} />
                    <Tooltip
                      contentStyle={tooltipStyle}
                      labelFormatter={(_l, pl) => {
                        const ts = (pl?.[0]?.payload as { ts?: string } | undefined)?.ts;
                        return ts ? fullLabel(ts, series.bucket) : '';
                      }}
                      formatter={(v: number) => [v, v === 1 ? 'Run' : 'Runs']}
                    />
                    <Bar dataKey="runs" name="Runs" fill="hsl(var(--primary))" radius={[3, 3, 0, 0]} maxBarSize={26} />
                  </BarChart>
                ) : (
                  <LineChart
                    data={series.points.map((p) => ({
                      ...p, label: tick(p.ts, series.bucket), cost: Number(p.cost_usd),
                    }))}
                    margin={{ top: 4, right: 4, bottom: 0, left: -20 }}
                  >
                    <CartesianGrid strokeDasharray="3 3" stroke="hsl(var(--border))" vertical={false} />
                    <XAxis dataKey="label" tick={{ fontSize: 11 }} stroke="hsl(var(--muted-foreground))" interval="preserveStartEnd" minTickGap={28} />
                    <YAxis tick={{ fontSize: 11 }} stroke="hsl(var(--muted-foreground))" tickFormatter={(v: number) => `$${v.toFixed(2)}`} />
                    <Tooltip
                      contentStyle={tooltipStyle}
                      labelFormatter={(_l, pl) => {
                        const ts = (pl?.[0]?.payload as { ts?: string } | undefined)?.ts;
                        return ts ? fullLabel(ts, series.bucket) : '';
                      }}
                      formatter={(v: number) => [`$${v.toFixed(3)}`, 'Model cost']}
                    />
                    {/* `linear`, not `monotone`: most buckets are zero, and a
                        smoothed curve bulges through the empty days either side
                        of a spike, drawing cost on days that had none. */}
                    <Line type="linear" dataKey="cost" name="Model cost" stroke="hsl(var(--warning))" strokeWidth={2} dot={{ r: 2 }} activeDot={{ r: 4 }} />
                  </LineChart>
                )}
              </ResponsiveContainer>
            )}
          </>
        )}
      </RemoteBoundary>

      <Link
        to={moreHref}
        className="mt-3 inline-flex items-center gap-1 self-start text-sm font-medium text-primary hover:underline"
      >
        {moreLabel} <ArrowRight className="h-3.5 w-3.5" />
      </Link>
    </section>
  );
};

export default UsageChartCard;
