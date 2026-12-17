import { Reports } from '@/lib/api/endpoints';
import { useRemoteData } from '@/lib/api/useRemoteData';

const currentFiscalYear = () => new Date().getFullYear();

export const EARLIEST_DATA_FISCAL_YEAR = 2020;

export interface FiscalPeriodPickerProps {
  fiscalYear: number;
  onFiscalYearChange: (fy: number) => void;
  quarter?: 0 | 1 | 2 | 3 | 4;
  onQuarterChange?: (q: 0 | 1 | 2 | 3 | 4) => void;
  earliestYear?: number;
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
  const rangeState = useRemoteData(['fiscal-year-range'], () =>
    Reports.fiscalYearRange());
  const range =
    rangeState.status === 'ok' || rangeState.status === 'partial'
      ? rangeState.data
      : null;

  const derivedOldest = earliestYear ?? range?.earliest_fiscal_year;
  const oldest = derivedOldest
    ?? Math.min(EARLIEST_DATA_FISCAL_YEAR, cfy - 1);
  const newest = Math.max(
    yearsAfter !== undefined ? cfy + yearsAfter : (range?.latest_fiscal_year ?? cfy + 1),
    cfy,
  );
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
