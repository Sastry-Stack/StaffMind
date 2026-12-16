/**
 * DateRangeFilter — quick date-range presets + optional custom range.
 *
 * Emits { from, to } as ISO date strings (yyyy-mm-dd) or nulls for "Any time".
 * Presets cover the ranges sellers actually ask for; "Custom" reveals two
 * date inputs. Reusable across every grid (server filters on the entity's
 * date column).
 */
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

// Calendar arithmetic on yyyy-mm-dd LOCAL day strings (in the user's zone).
// These are the days the user MEANS; the grid converts them to UTC instant
// bounds (instantRangeToUtc) before filtering an instant column.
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

/** Compute [from,to] LOCAL day bounds for a preset, in the user's timezone. */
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
      {/* shadcn Select, not a native <select>. A native one renders the
          OPERATING SYSTEM's menu — Segoe UI on Windows, its own blue
          highlight, square corners, no dark-mode awareness — so it was the
          one control on the toolbar that ignored the product's theme while
          sitting between two buttons that follow it. */}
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

// ── Facet-keyed variant ─────────────────────────────────────────────────────
//
// The toolbar control above drives the grid's single top-level `range` state
// (dateFrom/dateTo). A grid can only have ONE of those, so a SECOND date
// column — Est. Close beside Created — needs its range to ride a facet key
// like every other filter.
//
// Encoded as `preset:from:to` for the same reason AmountFacet encodes its
// bounds into one string: `GridFilterState.facets` is Record<string,string>,
// so riding a facet key means saved views persist it with no schema change.
// The PRESET is kept, not just the resolved days, so "this quarter" stays a
// rolling window rather than freezing to the dates it meant when saved.

export const encodeDateFacet = (v: DateRangeValue): string =>
  v.preset === 'any' ? '' : `${v.preset}:${v.from ?? ''}:${v.to ?? ''}`;

export const decodeDateFacet = (raw: string | null | undefined): DateRangeValue => {
  if (!raw) return EMPTY_RANGE;
  const [preset, from, to] = raw.split(':');
  // A stored preset is RE-RESOLVED against today, so a saved view's "this
  // quarter" follows the calendar instead of the quarter it was saved in.
  if (preset && preset !== 'custom') {
    const r = rangeForPreset(preset);
    return { preset, from: r.from, to: r.to };
  }
  return { preset: preset || 'any', from: from || null, to: to || null };
};

/** The control itself, with no popover — for a column-header funnel. */
export const DateRangeFacetBody = ({
  label, value, onChange,
}: {
  label: string;
  /** The facet string (see encodeDateFacet). '' = no filter. */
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

/** The day AFTER an ISO day string — for APIs whose upper bound is EXCLUSIVE.
 *
 *  The pickers above hand back INCLUSIVE days ("to 31 March" means the 31st),
 *  but a period boundary like `close_date_to` is half-open so a deal cannot
 *  fall in two quarters. Converting at the call site, once, beats every caller
 *  remembering — and forgetting silently drops the last day of the range. */
export const dayAfter = (isoDay: string): string => addDays(isoDay, 1);
