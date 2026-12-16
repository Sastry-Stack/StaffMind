import { formatCurrency } from '@/lib/format';
import type { Currency } from '@/lib/format';

/**
 * GoalProgressBar — the ONE place a goal's rollup renders (rule 12).
 *
 * Consumes GET /goals/{id}/rollup as-is — target / won_to_date /
 * provisional_won / in_pipeline / gap are ALL computed server-side through
 * the Formula Library (`revenue_formulas.gap`, `weighted_pipeline`); this
 * component never re-derives any of them, only lays the numbers out.
 *
 * No target set ⇒ no bar, no fabricated percentage — an honest line
 * instead (matches the "no evidence ⇒ no number" rule used for health
 * scores elsewhere in this app).
 */
export type GoalRollup = {
  target: number;
  won_to_date: number;
  provisional_won: number;
  in_pipeline: number;
  gap: number;
  tagged_opportunities: number;
};

export const toGoalRollup = (r: Record<string, unknown>): GoalRollup => ({
  target: Number(r.target ?? 0),
  won_to_date: Number(r.won_to_date ?? 0),
  provisional_won: Number(r.provisional_won ?? 0),
  in_pipeline: Number(r.in_pipeline ?? 0),
  gap: Number(r.gap ?? 0),
  tagged_opportunities: Number(r.tagged_opportunities ?? 0),
});

export const GoalProgressBar = ({
  rollup, loading, currency = 'USD',
}: {
  rollup: GoalRollup | null;
  loading?: boolean;
  currency?: string;
}) => {
  if (loading) {
    return <p className="mt-1.5 text-xs text-muted-foreground">Loading progress…</p>;
  }
  if (!rollup || rollup.target <= 0) {
    return (
      <p className="mt-1.5 text-xs text-muted-foreground">
        No target set — progress can't be measured against it.
      </p>
    );
  }

  const cur = currency as Currency;
  const pctWon = Math.max(0, Math.min(100, (rollup.won_to_date / rollup.target) * 100));
  const pctProvisional = Math.max(0, Math.min(100 - pctWon, (rollup.provisional_won / rollup.target) * 100));

  return (
    <div className="mt-1.5">
      <div className="flex items-start justify-between gap-2 text-xs">
        <span className="font-medium text-foreground">
          {formatCurrency(rollup.won_to_date, cur)} won / {formatCurrency(rollup.target, cur)} target
        </span>
        <span className={`shrink-0 whitespace-nowrap ${rollup.gap > 0 ? 'text-warning' : 'text-success'}`}>
          {rollup.gap > 0 ? `${formatCurrency(rollup.gap, cur)} gap` : 'Target met'}
        </span>
      </div>
      <div className="mt-1 flex h-1.5 w-full overflow-hidden rounded-full bg-muted">
        <div className="h-full bg-success" style={{ width: `${pctWon}%` }} />
        {pctProvisional > 0 && (
          <div className="h-full bg-warning/50" style={{ width: `${pctProvisional}%` }} />
        )}
      </div>
      {rollup.in_pipeline > 0 && (
        <p className="mt-1 text-xs text-muted-foreground">
          {formatCurrency(rollup.in_pipeline, cur)} weighted in pipeline
          {rollup.provisional_won > 0 && ` · ${formatCurrency(rollup.provisional_won, cur)} won (provisional)`}
        </p>
      )}
    </div>
  );
};

export default GoalProgressBar;
