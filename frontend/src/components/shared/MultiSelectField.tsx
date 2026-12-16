/**
 * MultiSelectField — the ONE multi-select FORM control (CLAUDE.md rule 12).
 *
 * The codebase already had two single-purpose selection controls and neither
 * fits a form field that holds several values:
 *
 *   • `EntityPicker` (components/pickers) is single-select — picking closes
 *     the popover and replaces the value.
 *   • `FacetFilter` / `FacetValueList` (components/enterprise) IS multi, but
 *     it is a GRID FILTER: its value is a comma-joined query-param string and
 *     its first row is "All …", meaning *no filter*. In a form, "none
 *     selected" and "all values" are opposite answers, so reusing it here
 *     would have shipped a control whose empty state reads as the wrong one.
 *
 * So this is the form-field shape, deliberately built once: an array value, a
 * trigger that shows what is chosen (removable chips, never a bare count), a
 * searchable checklist that STAYS OPEN while you pick — the entire point of a
 * multi-select is choosing several without reopening — and a clear-all.
 *
 * It reuses the pickers' `EntityOption` shape and the same Popover + Command
 * internals, so a form mixing the two reads as one family rather than two.
 *
 * The next multi-value field (industries, tags, regions on a report) uses THIS
 * — a second implementation is a defect, not a feature.
 */
import { useMemo, useState } from 'react';
import { AlertCircle, Check, ChevronDown, Loader2, X } from 'lucide-react';

import {
  Command,
  CommandEmpty,
  CommandGroup,
  CommandInput,
  CommandItem,
  CommandList,
} from '@/components/ui/command';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import type { EntityOption } from '@/components/pickers';
import { cn } from '@/lib/utils';

type Props = {
  /** Selected ids. Order is preserved in the order the user picked them. */
  value: string[];
  onChange: (ids: string[]) => void;
  options: EntityOption[];
  placeholder?: string;
  disabled?: boolean;
  /** True while the caller is still fetching `options`. */
  loading?: boolean;
  /** Shown when the caller's fetch failed — an honest error beats an empty list
   *  that reads as "nothing to choose". */
  error?: string | null;
  emptyMessage?: string;
  /** How many chips to render before collapsing the rest into "+N more".
   *  Keeps a long selection from growing the trigger to three lines. */
  maxChips?: number;
  className?: string;
  testid?: string;
  /** Extra classes for the popover list. The default binds its width to the
   *  TRIGGER, which truncates every long option when the trigger is deliberately
   *  compact — pass e.g. `min-w-[20rem]` so the list can be wider than the
   *  control that opens it. Opt-in, so existing callers keep the tied width. */
  contentClassName?: string;
  /** Forwarded to the trigger so `useFieldGuard.mark()` can flag this field. */
  id?: string;
  'aria-invalid'?: boolean;
  'aria-describedby'?: string;
};

export const MultiSelectField = ({
  value,
  onChange,
  options,
  placeholder = 'Select…',
  disabled = false,
  loading = false,
  error = null,
  emptyMessage = 'No matches.',
  maxChips = 3,
  className,
  testid,
  contentClassName,
  id,
  'aria-invalid': ariaInvalid,
  'aria-describedby': ariaDescribedBy,
}: Props) => {
  const [open, setOpen] = useState(false);

  // Resolve ids → options ONCE per render, and drop ids whose option is gone
  // (an offering deactivated between load and pick). A chip that can't name
  // itself would otherwise render as a blank pill.
  const chosen = useMemo(() => {
    const byId = new Map(options.map((o) => [o.id, o]));
    return value.map((id) => byId.get(id)).filter((o): o is EntityOption => !!o);
  }, [options, value]);

  const toggle = (id: string) =>
    onChange(value.includes(id) ? value.filter((x) => x !== id) : [...value, id]);

  const shown = chosen.slice(0, maxChips);
  const overflow = chosen.length - shown.length;

  return (
    // `modal` is REQUIRED, not cosmetic — and this control shipped without it,
    // which is the same defect EntityPicker fixed on 2026-08-25 (see the note
    // there). Radix Dialog is modal by default and wraps itself in
    // react-remove-scroll, which blocks wheel and touch scrolling everywhere
    // except its own subtree. PopoverContent is portaled to document.body,
    // i.e. OUTSIDE that subtree, so the list renders a scrollbar and the wheel
    // event is swallowed: only the first few rows are ever reachable. A modal
    // Popover mounts its own scroll lock LAST, which whitelists its own content
    // and hands scrolling back.
    //
    // It stayed latent because the comment below claims "the same layering +
    // sizing contract as EntityPicker" and the sizing half was copied while
    // this half was not. Found when the regions list reached 14 entries — the
    // first list in this control long enough to need scrolling at all.
    <Popover open={open} onOpenChange={setOpen} modal>
      <PopoverTrigger asChild>
        <button
          type="button"
          id={id}
          role="combobox"
          aria-expanded={open}
          aria-haspopup="listbox"
          aria-invalid={ariaInvalid}
          aria-describedby={ariaDescribedBy}
          disabled={disabled}
          data-testid={testid}
          className={cn(
            'flex min-h-10 w-full items-center justify-between gap-2 rounded-lg border border-border bg-background px-3 py-1.5 text-sm outline-none transition-colors',
            'hover:border-primary/30 focus:ring-2 focus:ring-ring disabled:cursor-not-allowed disabled:opacity-60',
            className,
          )}
        >
          {/* min-w-0 so a long offering name truncates instead of widening the
              trigger past the dialog (the grid min-content blowout). */}
          <span className="flex min-w-0 flex-wrap items-center gap-1 py-0.5">
            {chosen.length === 0 ? (
              <span className="text-muted-foreground">{placeholder}</span>
            ) : (
              <>
                {shown.map((o) => (
                  <span
                    key={o.id}
                    className="inline-flex max-w-full items-center gap-1 rounded-full border border-primary/30 bg-primary/10 px-2 py-0.5 text-xs font-medium text-primary"
                  >
                    <span className="truncate">{o.label}</span>
                    {!disabled && (
                      // A <button> inside the trigger button is invalid HTML,
                      // so this is a role="button" span with propagation
                      // stopped — removing a chip must not open the popover.
                      <span
                        role="button"
                        tabIndex={-1}
                        aria-label={`Remove ${o.label}`}
                        title={`Remove ${o.label}`}
                        onPointerDown={(e) => e.stopPropagation()}
                        onClick={(e) => {
                          e.stopPropagation();
                          e.preventDefault();
                          toggle(o.id);
                        }}
                        className="rounded-full p-0.5 hover:bg-primary/20"
                      >
                        <X className="h-3 w-3" />
                      </span>
                    )}
                  </span>
                ))}
                {overflow > 0 && (
                  <span className="text-xs text-muted-foreground">+{overflow} more</span>
                )}
              </>
            )}
          </span>
          <span className="flex shrink-0 items-center gap-1">
            {chosen.length > 0 && !disabled && (
              <span
                role="button"
                tabIndex={-1}
                aria-label="Clear all"
                title="Clear all"
                onPointerDown={(e) => e.stopPropagation()}
                onClick={(e) => {
                  e.stopPropagation();
                  e.preventDefault();
                  onChange([]);
                }}
                className="rounded p-0.5 text-muted-foreground hover:bg-accent hover:text-foreground"
              >
                <X className="h-3.5 w-3.5" />
              </span>
            )}
            {loading ? (
              <Loader2 className="h-4 w-4 animate-spin text-muted-foreground" />
            ) : error ? (
              <AlertCircle className="h-4 w-4 text-destructive" />
            ) : (
              <ChevronDown className="h-4 w-4 text-muted-foreground" />
            )}
          </span>
        </button>
      </PopoverTrigger>
      <PopoverContent
        // Same layering + sizing contract as EntityPicker: z-[70] clears the
        // z-50 dialog this usually opens inside, and the popover binds its
        // height to the space actually available so it scrolls internally
        // instead of bleeding past the modal frame.
        className={cn(
          'z-[70] w-[--radix-popover-trigger-width] overflow-hidden p-0 flex flex-col',
          contentClassName,
        )}
        align="start"
        side="bottom"
        sideOffset={6}
        collisionPadding={12}
        style={{ maxHeight: 'min(320px, var(--radix-popover-content-available-height, 320px))' }}
      >
        <Command className="flex-1 overflow-hidden">
          <CommandInput placeholder="Type to search…" />
          <CommandList className="max-h-none flex-1 overflow-y-auto" aria-multiselectable>
            {loading ? (
              <div className="flex items-center gap-2 px-3 py-6 text-xs text-muted-foreground">
                <Loader2 className="h-3 w-3 animate-spin" /> Loading…
              </div>
            ) : error ? (
              <div className="flex items-center gap-2 px-3 py-6 text-xs text-muted-foreground">
                <AlertCircle className="h-3 w-3 text-destructive" /> {error}
              </div>
            ) : options.length === 0 ? (
              <CommandEmpty>{emptyMessage}</CommandEmpty>
            ) : (
              <CommandGroup>
                {options.map((opt) => {
                  const on = value.includes(opt.id);
                  return (
                    <CommandItem
                      key={opt.id}
                      value={`${opt.label} ${opt.hint ?? ''} ${opt.id}`}
                      // No setOpen(false): picking several without reopening
                      // is the whole reason this control exists.
                      onSelect={() => toggle(opt.id)}
                      aria-selected={on}
                      className="flex items-center gap-2"
                    >
                      <span
                        className={cn(
                          'flex h-4 w-4 shrink-0 items-center justify-center rounded border',
                          on ? 'border-primary bg-primary text-primary-foreground' : 'border-border',
                        )}
                      >
                        {on && <Check className="h-3 w-3" />}
                      </span>
                      <div className="min-w-0 flex-1">
                        <p className="truncate text-sm">{opt.label}</p>
                        {opt.hint && (
                          <p className="truncate text-xs text-muted-foreground">{opt.hint}</p>
                        )}
                      </div>
                    </CommandItem>
                  );
                })}
              </CommandGroup>
            )}
          </CommandList>
        </Command>
      </PopoverContent>
    </Popover>
  );
};
