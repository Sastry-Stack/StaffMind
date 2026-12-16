/**
 * The ONE fiscal-year (+ optional quarter) picker (rule 12) — replaces the
 * near-duplicate hand-rolled FY selects on Book of Business and Forecasting,
 * and the total absence of one on Quota Attainment / Regional Performance.
 * Pass `quarter` + `onQuarterChange` to also render the Annual/Q1-Q4 pill
 * row (Forecasting's shape); omit both for a year-only picker (everyone
 * else). "Current FY" is the calendar year, matching the existing
 * approximation every page already used independently — this component
 * only centralizes it, it doesn't change what "current" means.
 */
import { Reports } from '@/lib/api/endpoints';
import { useRemoteData } from '@/lib/api/useRemoteData';

const currentFiscalYear = () => new Date().getFullYear();

/** FALLBACK ONLY — used when the range endpoint has not answered yet, or
 *  cannot be reached.
 *
 *  This was the picker's real floor until 2026-12-11, as a hardcoded anchor:
 *  measured once (2026-09-09) against ONE migrated Dynamics book, whose
 *  earliest backdated `created_at` was 2019-04-17. Two problems followed.
 *  It offered seven empty years to a book whose first closed deal is
 *  2022-10-17 — the same "offer a choice that leads nowhere" fault as a
 *  region with no numbers. And it was one year below what the API accepts:
 *  `fiscal_year` is validated `ge=2020` in eight routers and schemas, so
 *  picking FY 2019 produced a guaranteed 422 and a red error box.
 *
 *  The years now come from `GET /reports/fiscal-year-range`, derived from
 *  the org's own targets, actuals and pipeline. A constant cannot know when
 *  a tenant's data starts; only the data can. */
export const EARLIEST_DATA_FISCAL_YEAR = 2020;

export interface FiscalPeriodPickerProps {
  fiscalYear: number;
  onFiscalYearChange: (fy: number) => void;
  quarter?: 0 | 1 | 2 | 3 | 4;
  onQuarterChange?: (q: 0 | 1 | 2 | 3 | 4) => void;
  /** The oldest fiscal year to offer. Defaults to the first year this org has
   *  data for; pass a later one for a deliberately narrow picker. */
  /** Override the derived floor. Omit to use the org's data. */
  earliestYear?: number;
  /** Override how far ahead to offer. Omit to use the org's data. */
  yearsAfter?: number;
  className?: string;
}

export const FiscalPeriodPicker = ({
  fiscalYear,
  onFiscalYearChange,
  quarter,
  onQuarterChange,
  earliestYear,
  yearsAfter,
  className = '',
}: FiscalPeriodPickerProps) => {
  const cfy = currentFiscalYear();
  // The years come from the org's own data (targets, actuals, pipeline),
  // not from a constant. One shared query key, so the four pages that mount
  // this picker make ONE request between them rather than four.
  const rangeState = useRemoteData(['fiscal-year-range'], () =>
    Reports.fiscalYearRange());
  const range =
    rangeState.status === 'ok' || rangeState.status === 'partial'
      ? rangeState.data
      : null;

  // Explicit props still win — a deliberately narrow picker is a caller's
  // decision. Otherwise the server's answer, and only if neither exists the
  // fallback constant, which is now the API's floor rather than a guess.
  //
  // NOTE the asymmetry, which is the whole point: a DERIVED floor is used
  // as-is, never widened to `cfy - 1`. That widening was correct when the
  // input was a constant (it guaranteed last year was always reachable),
  // but against a real range it puts back exactly what this change removes
  // — a year with nothing behind it. Measured here: the local book starts
  // in FY 2026, and the min() was still offering FY 2025.
  const derivedOldest = earliestYear ?? range?.earliest_fiscal_year;
  const oldest = derivedOldest
    ?? Math.min(EARLIEST_DATA_FISCAL_YEAR, cfy - 1);
  // The server already adds a year ahead (targets are set before the year
  // they describe). `yearsAfter` stays an override for callers that want
  // more, and the fallback keeps the old +1 behaviour.
  const newest = Math.max(
    yearsAfter !== undefined ? cfy + yearsAfter : (range?.latest_fiscal_year ?? cfy + 1),
    cfy,
  );
  // Newest first: the year somebody wants is almost always this one or last
  // one, and a list that opens on the oldest makes them scroll past years of
  // history to reach it.
  const years = Array.from(
    { length: Math.max(1, newest - oldest + 1) },
    (_, i) => newest - i,
  );
  const showQuarters = quarter !== undefined && !!onQuarterChange;

  return (
    <div className={`flex flex-wrap items-center gap-2 ${className}`}>
      <div className="inline-flex items-center gap-1.5">
        <label htmlFor="fiscal-period-picker-fy" className="text-xs text-muted-foreground">
          Fiscal year
        </label>
        <select
          id="fiscal-period-picker-fy"
          value={fiscalYear}
          onChange={(e) => onFiscalYearChange(Number(e.target.value))}
          className="h-8 rounded-md border border-input bg-background px-2 text-sm outline-none focus:ring-2 focus:ring-ring"
        >
          {years.map((y) => (
            <option key={y} value={y}>FY {y}</option>
          ))}
        </select>
      </div>
      {showQuarters && (
        <div className="inline-flex rounded-lg border border-border bg-background p-0.5">
          {([0, 1, 2, 3, 4] as const).map((q) => {
            const active = quarter === q;
            const label = q === 0 ? 'FY' : `Q${q}`;
            return (
              <button
                key={q}
                type="button"
                onClick={() => onQuarterChange!(q)}
                className={`rounded-md px-2.5 py-1 text-xs font-medium transition-colors ${
                  active ? 'bg-primary text-primary-foreground' : 'text-muted-foreground hover:bg-accent'
                }`}
                title={q === 0 ? 'Annual (full fiscal year)' : `Quarter ${q}`}
              >
                {label}
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
};
