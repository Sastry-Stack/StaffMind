import { cn } from '@/lib/utils';
import type { StaffingLeadMarket } from '@/lib/api/endpoints';

export const MARKET_ORDER: StaffingLeadMarket[] = ['net_new', 'existing_msa', 'existing_no_msa'];
export const MARKET_SWATCH: Record<StaffingLeadMarket, string> = {
  net_new: 'bg-[#2a78d6] dark:bg-[#3987e5]',
  existing_msa: 'bg-[#eb6834] dark:bg-[#d95926]',
  existing_no_msa: 'bg-[#1baf7a] dark:bg-[#199e70]',
};
export const CHART_STAGES = ['new', 'working'] as const;
const STAGES = CHART_STAGES;
const BAR_PX = 140;

export const LeadStageChart = ({
  grid, stageLabels, marketLabels, selected, onPick,
}: {
  grid: Record<string, Record<string, number>>;
  stageLabels: Record<string, string>;
  marketLabels: Record<string, string>;
  selected?: { stage: string; market: string } | null;
  onPick: (stage: string, market: StaffingLeadMarket) => void;
}) => {
  const totals = STAGES.map((s) => MARKET_ORDER.reduce((a, m) => a + (grid[s]?.[m] ?? 0), 0));
  const max = Math.max(1, ...totals);
  return (
    <div className="rounded-xl border border-border bg-card p-4" data-testid="lead-stage-chart">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">Leads by stage</h2>
        <ul className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground" aria-label="Legend">
          {MARKET_ORDER.map((m) => (
            <li key={m} className="inline-flex items-center gap-1.5">
              <span className={cn('h-2.5 w-2.5 rounded-sm', MARKET_SWATCH[m])} aria-hidden />
              {marketLabels[m] ?? m}
            </li>
          ))}
        </ul>
      </div>
      <div className="mt-3 grid grid-cols-2 gap-4">
        {STAGES.map((s, i) => {
          const total = totals[i];
          const h = Math.round((total / max) * BAR_PX);
          return (
            <div key={s} className="flex flex-col items-center" data-testid={`lead-stage-${s}`}>
              <span className="mb-1 text-sm font-semibold tabular-nums" data-testid={`lead-stage-total-${s}`}>{total}</span>
              <div className="flex w-full max-w-[72px] flex-col-reverse justify-start" style={{ height: BAR_PX }}>
                <div className="flex flex-col-reverse gap-0.5" style={{ height: h }}>
                  {MARKET_ORDER.map((m) => {
                    const n = grid[s]?.[m] ?? 0;
                    if (!n) return null;
                    const on = selected?.stage === s && selected?.market === m;
                    const name = `${stageLabels[s] ?? s}: ${n} ${marketLabels[m] ?? m}`;
                    return (
                      <button key={m} type="button" onClick={() => onPick(s, m)}
                        title={`${name} — show these leads`} aria-label={name} aria-pressed={on}
                        data-testid={`lead-stage-${s}-${m}`}
                        className={cn('w-full transition-opacity first:rounded-b-sm last:rounded-t-sm hover:opacity-85',
                          MARKET_SWATCH[m], on && 'ring-2 ring-foreground ring-offset-1 ring-offset-background')}
                        style={{ flexGrow: n, flexBasis: 0, minHeight: 4 }} />
                    );
                  })}
                </div>
              </div>
              <span className="mt-2 text-center text-xs text-muted-foreground">{stageLabels[s] ?? s}</span>
            </div>
          );
        })}
      </div>
      <p className="mt-2 text-xs text-muted-foreground">Click a segment to see those leads.</p>
    </div>
  );
};

export default LeadStageChart;
