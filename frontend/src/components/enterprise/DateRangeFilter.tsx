import { useState } from 'react';
import { CalendarRange } from 'lucide-react';
import { localTodayISO } from '@/lib/format';
import {
  Select, SelectContent, SelectItem, SelectTrigger, SelectValue,
} from '@/components/ui/select';

export interface DateRangeValue {
  preset: string;
  from: string | null;
  to: string | null;
}

export const EMPTY_RANGE: DateRangeValue = { preset: 'any', from: null, to: null };

const addDays = (isoDay: string, days: number): string => {
  const [y, m, d] = isoDay.split('-').map(Number);
  const dt = new Date(Date.UTC(y, m - 1, d));
  dt.setUTCDate(dt.getUTCDate() + days);
  return dt.toISOString().slice(0, 10);
};
const firstOfMonth = (isoDay: string): string => `${isoDay.slice(0, 7)}-01`;
const firstOfYear = (isoDay: string): string => `${isoDay.slice(0, 4)}-01-01`;
const firstOfQuarter = (isoDay: string): string => {
  const [y, m] = isoDay.split('-').map(Number);
  const q = Math.floor((m - 1) / 3) * 3 + 1;
  return `${y}-${String(q).padStart(2, '0')}-01`;
};

export function rangeForPreset(preset: string): { from: string | null; to: string | null } {
  const today = localTodayISO();
  switch (preset) {
    case 'today': return { from: today, to: today };
    case 'last7': return { from: addDays(today, -6), to: today };
    case 'last30': return { from: addDays(today, -29), to: today };
    case 'month': return { from: firstOfMonth(today), to: today };
    case 'quarter': return { from: firstOfQuarter(today), to: today };
    case 'year': return { from: firstOfYear(today), to: today };
    default: return { from: null, to: null };
  }
}

const PRESETS: { value: string; label: string }[] = [
  { value: 'any', label: 'Any time' },
  { value: 'today', label: 'Today' },
  { value: 'last7', label: 'Last 7 days' },
  { value: 'last30', label: 'Last 30 days' },
  { value: 'month', label: 'This month' },
  { value: 'quarter', label: 'This quarter' },
  { value: 'year', label: 'This year' },
  { value: 'custom', label: 'Custom…' },
];

export const DateRangeFilter = ({
  label = 'Date',
  value,
  onChange,
}: {
  label?: string;
  value: DateRangeValue;
  onChange: (v: DateRangeValue) => void;
}) => {
  const [custom, setCustom] = useState({ from: value.from ?? '', to: value.to ?? '' });

  const pick = (preset: string) => {
    if (preset === 'custom') {
      onChange({ preset, from: custom.from || null, to: custom.to || null });
    } else {
      const { from, to } = rangeForPreset(preset);
      onChange({ preset, from, to });
    }
  };

  return (
    <div className="flex items-center gap-2">
      <Select value={value.preset} onValueChange={pick}>
        <SelectTrigger
          aria-label={`${label} range`}
          className="h-9 w-[150px] gap-2 rounded-lg text-sm"
        >
          <CalendarRange className="h-4 w-4 shrink-0 text-muted-foreground" />
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          {PRESETS.map((p) => (
            <SelectItem key={p.value} value={p.value}>{p.label}</SelectItem>
          ))}
        </SelectContent>
      </Select>
      {value.preset === 'custom' && (
        <div className="flex items-center gap-1">
          <input
            type="date" value={custom.from}
            onChange={(e) => { const c = { ...custom, from: e.target.value }; setCustom(c); onChange({ preset: 'custom', from: c.from || null, to: c.to || null }); }}
            className="h-9 rounded-lg border border-input bg-background px-2 text-sm ring-offset-background focus:outline-none focus:ring-2 focus:ring-ring focus:ring-offset-2"
          />
          <span className="text-muted-foreground">–</span>
          <input
            type="date" value={custom.to}
            onChange={(e) => { const c = { ...custom, to: e.target.value }; setCustom(c); onChange({ preset: 'custom', from: c.from || null, to: c.to || null }); }}
            className="h-9 rounded-lg border border-input bg-background px-2 text-sm ring-offset-background focus:outline-none focus:ring-2 focus:ring-ring focus:ring-offset-2"
          />
        </div>
      )}
    </div>
  );
};

export default DateRangeFilter;


export const encodeDateFacet = (v: DateRangeValue): string =>
  v.preset === 'any' ? '' : `${v.preset}:${v.from ?? ''}:${v.to ?? ''}`;

export const decodeDateFacet = (raw: string | null | undefined): DateRangeValue => {
  if (!raw) return EMPTY_RANGE;
  const [preset, from, to] = raw.split(':');
  if (preset && preset !== 'custom') {
    const r = rangeForPreset(preset);
    return { preset, from: r.from, to: r.to };
  }
  return { preset: preset || 'any', from: from || null, to: to || null };
};

export const DateRangeFacetBody = ({
  label, value, onChange,
}: {
  label: string;
  value: string;
  onChange: (v: string) => void;
}) => (
  <div className="p-1 [&>div]:flex-col [&>div]:items-stretch [&>div]:gap-2 [&_button[role=combobox]]:w-full">
    <DateRangeFilter
      label={label}
      value={decodeDateFacet(value)}
      onChange={(v) => onChange(encodeDateFacet(v))}
    />
  </div>
);

export const dayAfter = (isoDay: string): string => addDays(isoDay, 1);
