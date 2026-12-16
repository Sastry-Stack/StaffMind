/**
 * DateField — THE date input for this application (rule 12).
 *
 * Before this component there were two incompatible ways to ask for a date and
 * no shared one: 12 files hand-rolled a native `<input type="date">` and 12
 * hand-rolled their own Calendar-in-Popover. That is why the same bug appeared
 * in two different forms at once (UAT 2026-08-26, "the date picker is going out
 * of screen") — there was no single place to fix it.
 *
 * Two reasons a native `<input type="date">` is not acceptable here:
 *
 *  1. THEME. The dropdown is drawn by the BROWSER, so it cannot inherit the
 *     app's palette, radius, dark mode or font. It always looks foreign.
 *  2. PLACEMENT. For the same reason we cannot position it. On the Audit Log
 *     filters the native popup rendered OVER the page header; on the
 *     opportunity create forms it opened off the bottom of the screen. Nothing
 *     in our CSS can reach it.
 *
 * So: Radix Popover + our own Calendar, with placement pinned explicitly rather
 * than left to the defaults —
 *
 *  - `side="bottom"` + `sideOffset` so it opens BELOW the field, not over it.
 *  - `collisionPadding` so when the field sits low in a dialog (the wizard's
 *    step 3 is the case that broke) Radix flips it upward with a margin
 *    instead of flush against the viewport edge.
 *  - `modal` on the Popover. Inside a Radix Dialog, `react-remove-scroll`
 *    blocks wheel events outside the Dialog's own subtree, and PopoverContent
 *    is portaled to `document.body` — i.e. outside it. Without `modal` the
 *    calendar renders but will not scroll or dismiss correctly. (Learned the
 *    hard way on the account/offering pickers.)
 *
 * Refusals ride the ONE mechanism (rule 12): pass the `useFieldGuard` instance
 * and the field key, and the trigger picks up `aria-invalid` + the shared
 * INVALID_FIELD highlight, so `guard.block(field, …)` can focus and scroll to
 * it like any other input. The highlight classes are never spelled out here —
 * they live only in `INVALID_FIELD`.
 */
import { useState } from 'react';
import { format, parseISO } from 'date-fns';
import { Calendar as CalendarIcon, X } from 'lucide-react';

import { Calendar } from '@/components/ui/calendar';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import { FieldError } from '@/components/shared/FieldError';
import type { FieldGuard } from '@/lib/forms/useFieldGuard';
import { cn } from '@/lib/utils';

export interface DateFieldProps<K extends string> {
  /** ISO `yyyy-MM-dd`, or '' for unset. Kept as a string, not a Date, because
   *  that is what every API in this app sends and receives — converting at the
   *  edges avoids a timezone shift on the way in and out. */
  value: string;
  onChange: (iso: string) => void;
  /** Shown when empty. */
  placeholder?: string;
  /** Block days before today. An expected close date in the past is almost
   *  always a typo; today itself stays selectable for "closing today". Off by
   *  default — a filter or a historical date legitimately looks backwards. */
  disablePast?: boolean;
  /** Wire up a refusal: the guard instance plus this control's field key. The
   *  real `FieldGuard` type, not a narrowed structural copy — `FieldError`
   *  needs `isBlocked`/`errorId` too, and a narrower prop type here would only
   *  buy a cast at the call site. */
  guard?: FieldGuard<K>;
  field?: K;
  /** Render the guard's message in the (sr-only) FieldError slot. Only when a
   *  guard + field are supplied. */
  showFieldError?: boolean;
  className?: string;
  triggerClassName?: string;
  'data-testid'?: string;
  disabled?: boolean;
  /** Hide the inline clear affordance for a field that must hold a value. */
  allowClear?: boolean;
  /** Selectable year span for the caption dropdowns, as offsets from this year.
   *  The default reaches back a little (an audit filter, a historical date) and
   *  well forward (a multi-year deal). */
  yearsBack?: number;
  yearsForward?: number;
}

/** ISO from a Date using its LOCAL parts. `toISOString()` would shift the day
 *  backwards for anyone east of UTC — a date picked as the 1st arriving as the
 *  31st is the classic version of this bug. */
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
                // A span, not a nested <button>: a button inside the
                // PopoverTrigger button is invalid HTML and React warns. The
                // role + key handler keep it reachable from the keyboard.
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
        {/* Placement is pinned, not defaulted — see the header comment. */}
        <PopoverContent
          align="start"
          side="bottom"
          sideOffset={6}
          collisionPadding={16}
          className="w-auto p-0"
        >
          <Calendar
            mode="single"
            // Month + year DROPDOWNS, not just < > arrows. A close date is
            // routinely months or a year out, and stepping there one month at a
            // time is twelve clicks; "dropdown-buttons" keeps the arrows for
            // nudging by one month while adding the direct jump.
            captionLayout="dropdown-buttons"
            fromYear={thisYear - yearsBack}
            toYear={thisYear + yearsForward}
            defaultMonth={value ? parseISO(value) : undefined}
            selected={value ? parseISO(value) : undefined}
            onSelect={(d) => {
              // undefined = the user re-clicked the selected day to deselect.
              // Honour it as a clear rather than ignoring the interaction.
              onChange(d ? toIso(d) : '');
              if (d) setOpen(false);
            }}
            disabled={disablePast ? (d) => d < startOfToday() : undefined}
            initialFocus
          />
          {allowClear && value && (
            // Re-clicking the selected day to deselect is not discoverable, so
            // say it out loud.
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
