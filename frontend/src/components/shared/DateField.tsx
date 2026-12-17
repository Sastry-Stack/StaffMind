import { useState } from 'react';
import { format, parseISO } from 'date-fns';
import { Calendar as CalendarIcon, X } from 'lucide-react';

import { Calendar } from '@/components/ui/calendar';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import { FieldError } from '@/components/shared/FieldError';
import type { FieldGuard } from '@/lib/forms/useFieldGuard';
import { cn } from '@/lib/utils';

export interface DateFieldProps<K extends string> {
  value: string;
  onChange: (iso: string) => void;
  placeholder?: string;
  disablePast?: boolean;
  guard?: FieldGuard<K>;
  field?: K;
  showFieldError?: boolean;
  className?: string;
  triggerClassName?: string;
  'data-testid'?: string;
  disabled?: boolean;
  allowClear?: boolean;
  yearsBack?: number;
  yearsForward?: number;
}

const toIso = (d: Date) =>
  `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;

const startOfToday = () => {
  const t = new Date();
  t.setHours(0, 0, 0, 0);
  return t;
};

export function DateField<K extends string>({
  value,
  onChange,
  placeholder = 'Pick a date',
  disablePast = false,
  guard,
  field,
  showFieldError = true,
  className,
  triggerClassName,
  'data-testid': testId,
  disabled = false,
  allowClear = true,
  yearsBack = 5,
  yearsForward = 10,
}: DateFieldProps<K>) {
  const thisYear = new Date().getFullYear();
  const [open, setOpen] = useState(false);
  const marks = guard && field ? guard.mark(field) : {};
  const invalid = guard && field ? guard.bad(field) : undefined;

  return (
    <div className={className}>
      <Popover open={open} onOpenChange={setOpen} modal>
        <PopoverTrigger asChild>
          <button
            type="button"
            disabled={disabled}
            data-testid={testId}
            {...marks}
            className={cn(
              'flex w-full items-center justify-between gap-2 rounded-lg border border-border',
              'bg-background px-3 py-2 text-sm outline-none transition-colors',
              'hover:bg-accent focus:ring-2 focus:ring-primary/20',
              'disabled:cursor-not-allowed disabled:opacity-50',
              triggerClassName,
              invalid,
            )}
          >
            <span className={value ? 'text-foreground' : 'text-muted-foreground'}>
              {value ? format(parseISO(value), 'PPP') : placeholder}
            </span>
            <span className="flex shrink-0 items-center gap-1">
              {allowClear && value && !disabled && (
                <span
                  role="button"
                  tabIndex={0}
                  aria-label="Clear date"
                  title="Clear date"
                  onClick={(e) => { e.stopPropagation(); e.preventDefault(); onChange(''); }}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' || e.key === ' ') {
                      e.stopPropagation(); e.preventDefault(); onChange('');
                    }
                  }}
                  className="rounded p-0.5 text-muted-foreground hover:bg-muted hover:text-foreground"
                >
                  <X className="h-3.5 w-3.5" />
                </span>
              )}
              <CalendarIcon className="h-4 w-4 text-muted-foreground" />
            </span>
          </button>
        </PopoverTrigger>
        <PopoverContent
          align="start"
          side="bottom"
          sideOffset={6}
          collisionPadding={16}
          className="w-auto p-0"
        >
          <Calendar
            mode="single"
            captionLayout="dropdown-buttons"
            fromYear={thisYear - yearsBack}
            toYear={thisYear + yearsForward}
            defaultMonth={value ? parseISO(value) : undefined}
            selected={value ? parseISO(value) : undefined}
            onSelect={(d) => {
              onChange(d ? toIso(d) : '');
              if (d) setOpen(false);
            }}
            disabled={disablePast ? (d) => d < startOfToday() : undefined}
            initialFocus
          />
          {allowClear && value && (
            <div className="border-t border-border p-2">
              <button
                type="button"
                onClick={() => { onChange(''); setOpen(false); }}
                className="w-full rounded-md px-2 py-1.5 text-xs font-medium text-muted-foreground hover:bg-accent hover:text-foreground"
              >
                Clear date
              </button>
            </div>
          )}
        </PopoverContent>
      </Popover>
      {guard && field && showFieldError && (
        <FieldError guard={guard} field={field} />
      )}
    </div>
  );
}

export default DateField;
