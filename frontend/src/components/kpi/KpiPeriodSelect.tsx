import { useState } from 'react';
import { ChevronDown } from 'lucide-react';

import type { KpiRange, TodayKpiPeriod } from '@/lib/api/endpoints';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';

const NAMED: { value: TodayKpiPeriod; label: string }[] = [
  { value: 'week', label: 'Week' },
  { value: 'month', label: 'Month' },
  { value: 'quarter', label: 'Quarter' },
  { value: 'year', label: 'Year' },
];

const iso = (d: Date) => d.toISOString().slice(0, 10);
const fmt = (s: string, withYear: boolean) =>
  new Date(s + 'T00:00:00').toLocaleDateString(undefined, {
    month: 'short', day: 'numeric', ...(withYear ? { year: 'numeric' } : {}),
  });

const yearOf = (s: string) => s.slice(0, 4);

function triggerLabel(r: KpiRange): string {
  if (r.period === 'custom') {
    const thisYear = String(new Date().getFullYear());
    const sameCurrentYear = yearOf(r.start) === thisYear && yearOf(r.end) === thisYear;
    const withYear = !sameCurrentYear;
    return `${fmt(r.start, withYear)} – ${fmt(r.end, withYear)}`;
  }
  return NAMED.find((n) => n.value === r.period)?.label ?? 'Quarter';
}

export function KpiPeriodSelect({
  value,
  onChange,
}: {
  value: KpiRange;
  onChange: (r: KpiRange) => void;
}) {
  const [open, setOpen] = useState(false);
  const [from, setFrom] = useState(value.start ?? iso(new Date(Date.now() - 30 * 86400e3)));
  const [to, setTo] = useState(value.end ?? iso(new Date()));

  const pickNamed = (period: TodayKpiPeriod) => { onChange({ period }); setOpen(false); };
  const applyCustom = (f: string, t: string) => {
    if (f && t && f < t) onChange({ period: 'custom', start: f, end: t });
  };

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <button
          type="button"
          aria-label="KPI period"
          className="inline-flex h-8 max-w-[15rem] items-center gap-1 rounded-lg border border-border bg-card px-2.5 text-xs font-medium text-foreground outline-none hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring"
          title={triggerLabel(value)}
        >
          <span className="truncate">{triggerLabel(value)}</span>
          <ChevronDown className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
        </button>
      </PopoverTrigger>
      <PopoverContent align="end" className="w-56 p-2">
        <div className="grid grid-cols-2 gap-1">
          {NAMED.map((n) => (
            <button
              key={n.value}
              type="button"
              onClick={() => pickNamed(n.value)}
              className={`rounded-md px-2.5 py-1.5 text-xs font-medium transition-colors ${
                value.period === n.value
                  ? 'bg-primary text-primary-foreground'
                  : 'text-muted-foreground hover:bg-accent hover:text-foreground'
              }`}
            >
              {n.label}
            </button>
          ))}
        </div>
        <div className="mt-2 border-t border-border pt-2">
          <p className={`mb-1.5 text-xs font-semibold uppercase tracking-wide ${
            value.period === 'custom' ? 'text-primary' : 'text-muted-foreground'
          }`}>
            Custom range
          </p>
          <div className="space-y-1.5">
            <div>
              <label
                htmlFor="kpi-range-from"
                className="mb-0.5 block text-[11px] font-medium text-muted-foreground"
              >
                From
              </label>
              <input
                id="kpi-range-from"
                type="date"
                value={from}
                max={to || undefined}
                onChange={(e) => { setFrom(e.target.value); applyCustom(e.target.value, to); }}
                className="h-8 w-full rounded-md border border-border bg-card px-2 text-xs text-foreground outline-none focus-visible:ring-2 focus-visible:ring-ring"
              />
            </div>
            <div>
              <label
                htmlFor="kpi-range-to"
                className="mb-0.5 block text-[11px] font-medium text-muted-foreground"
              >
                To
              </label>
              <input
                id="kpi-range-to"
                type="date"
                value={to}
                min={from || undefined}
                onChange={(e) => { setTo(e.target.value); applyCustom(from, e.target.value); }}
                className="h-8 w-full rounded-md border border-border bg-card px-2 text-xs text-foreground outline-none focus-visible:ring-2 focus-visible:ring-ring"
              />
            </div>
          </div>
        </div>
      </PopoverContent>
    </Popover>
  );
}

export default KpiPeriodSelect;
