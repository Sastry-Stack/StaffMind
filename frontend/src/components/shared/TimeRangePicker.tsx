import { Clock, ChevronDown } from 'lucide-react';
import {
  DropdownMenu, DropdownMenuTrigger, DropdownMenuContent, DropdownMenuItem,
} from '@/components/ui/dropdown-menu';
import { getUserTimeZone } from '@/lib/format';

export interface TimeRange {
  label: string;
  days: number;
}

export const TIME_RANGES: readonly TimeRange[] = [
  { label: '1 day', days: 1 },
  { label: '7 days', days: 7 },
  { label: '15 days', days: 15 },
] as const;

export const TIME_RANGES_MORE: readonly TimeRange[] = [
  { label: '30 days', days: 30 },
  { label: '90 days', days: 90 },
  { label: '12 months', days: 365 },
] as const;

export const ALL_TIME_RANGES: readonly TimeRange[] = [
  ...TIME_RANGES, ...TIME_RANGES_MORE,
] as const;

export interface TimeRangePickerProps {
  value: number;
  onChange: (days: number) => void;
  ranges?: readonly TimeRange[];
  moreRanges?: readonly TimeRange[];
  className?: string;
}

export const TimeRangePicker = ({
  value,
  onChange,
  ranges = TIME_RANGES,
  moreRanges = TIME_RANGES_MORE,
  className = '',
}: TimeRangePickerProps) => {
  const selectedFromMore = moreRanges.find((r) => r.days === value);
  const shown = selectedFromMore ? [...ranges, selectedFromMore] : ranges;
  const overflow = moreRanges.filter((r) => r.days !== value);

  return (
    <div className={`inline-flex items-center gap-1.5 ${className}`}>
      <Clock className="h-3.5 w-3.5 text-muted-foreground" aria-hidden />
      <div className="inline-flex rounded-lg border border-border bg-background p-0.5">
        {shown.map((r) => {
          const active = value === r.days;
          return (
            <button
              key={r.days}
              type="button"
              aria-pressed={active}
              onClick={() => onChange(r.days)}
              className={`rounded-md px-2.5 py-1 text-xs font-medium transition-colors ${
                active
                  ? 'bg-primary text-primary-foreground'
                  : 'text-muted-foreground hover:bg-accent hover:text-foreground'
              }`}
            >
              {r.label}
            </button>
          );
        })}
        {overflow.length > 0 && (
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <button
                type="button"
                aria-label="More time ranges"
                className="inline-flex items-center gap-0.5 rounded-md px-2 py-1 text-xs font-medium text-muted-foreground transition-colors hover:bg-accent hover:text-foreground"
              >
                More <ChevronDown className="h-3 w-3" />
              </button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end" className="min-w-[8rem]">
              {overflow.map((r) => (
                <DropdownMenuItem key={r.days} onClick={() => onChange(r.days)}>
                  {r.label}
                </DropdownMenuItem>
              ))}
            </DropdownMenuContent>
          </DropdownMenu>
        )}
      </div>
    </div>
  );
};

export const asOfLabel = (d: Date = new Date()): string =>
  `as of ${d.toLocaleString(undefined, {
    timeZone: getUserTimeZone(),
    month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit',
  })}`;
