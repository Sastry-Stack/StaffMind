/**
 * Generic combobox picker backed by an arbitrary fetcher.
 *
 * Phase 1 Slice A — eliminates the "paste a UUID" anti-pattern across
 * Create Lead / Create Opportunity / Reassign / Convert wizards. Build
 * one generic <EntityPicker> + a thin wrapper per entity type so every
 * picker shares the same UX (popover, type-ahead, empty state).
 *
 * Usage:
 *   <EntityPicker
 *     value={accountId}
 *     onChange={setAccountId}
 *     placeholder="Pick an account"
 *     loader={() => Accounts.list({ page_size: 200 })
 *                     .then((r) => unwrapList(r, (a) => ({ id: a.id, label: a.name })))}
 *   />
 *
 * The `loader` callback returns a plain `EntityOption[]`. Concrete pickers
 * (AccountPicker / ContactPicker / etc.) below wire the loader once so
 * pages don't have to repeat the adapter logic.
 */
import { useEffect, useMemo, useRef, useState } from 'react';
import { ChevronDown, Check, Loader2, AlertCircle, Plus, X } from 'lucide-react';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import {
  Command,
  CommandEmpty,
  CommandGroup,
  CommandInput,
  CommandItem,
  CommandList,
} from '@/components/ui/command';
import { cn } from '@/lib/utils';

export type EntityOption = {
  id: string;
  label: string;
  // Optional secondary line shown under the label in the dropdown row.
  hint?: string | null;
  // Optional default currency (regions carry one) so a caller can default a
  // money field when the option is picked. Purely advisory data on the option.
  currency?: string | null;
  // Optional owning region (accounts carry one) so a caller can default a
  // region field when the option is picked. Advisory in the same way
  // `currency` is: the picker never acts on it, the caller decides.
  regionId?: string | null;
};

type Props = {
  value: string;
  onChange: (id: string, opt: EntityOption | null) => void;
  loader: () => Promise<EntityOption[]>;
  placeholder?: string;
  disabled?: boolean;
  emptyMessage?: string;
  // When `null`, the picker treats the dependency as "not yet ready" and
  // shows a disabled state — used for ContactPicker which needs an
  // account_id to fetch contacts for.
  dependencyKey?: string | null;
  // Force a re-fetch when this changes (e.g. account_id for contacts).
  reloadKey?: unknown;
  // Side-effect when the active value's option is resolved — lets the
  // caller capture the chosen label (e.g. to default an opportunity name
  // from the account name).
  className?: string;
  testid?: string;
  /** When provided, renders a "+ Add new" footer button in the popover.
   *  Callers wire this to open an inline create modal (and typically
   *  gate visibility by role themselves before passing the callback). */
  onAddNew?: () => void;
  /** Label for the onAddNew footer button. The Plus icon is rendered
   *  automatically — pass plain text only (e.g. "Add new region"). */
  addNewLabel?: string;
  /** Show an inline "×" to CLEAR the current selection (emits onChange('',
   *  null)). Default true — required fields still validate on submit; set
   *  false only where an empty value is genuinely never allowed. */
  clearable?: boolean;
  /** Server-side type-ahead. Without this, the picker filters the base
   *  loader's page CLIENT-side — record #201 of a large directory was
   *  unpickable everywhere. When provided, typing calls this (debounced)
   *  and the server does the matching over the full population. */
  searchLoader?: (query: string) => Promise<EntityOption[]>;
};

const _LOADING = Symbol('loading');

export const EntityPicker = ({
  value,
  onChange,
  loader,
  placeholder = 'Pick one…',
  disabled = false,
  emptyMessage = 'No matches.',
  dependencyKey,
  reloadKey,
  className,
  testid,
  onAddNew,
  addNewLabel = 'Add new',
  clearable = true,
  searchLoader,
}: Props) => {
  const [open, setOpen] = useState(false);
  const [options, setOptions] = useState<EntityOption[] | typeof _LOADING | { error: string }>(_LOADING);
  const [baseOptions, setBaseOptions] = useState<EntityOption[]>([]);
  const [query, setQuery] = useState('');
  // The chosen option is remembered so a server-searched selection keeps
  // its label even after the result set changes underneath it.
  const [chosen, setChosen] = useState<EntityOption | null>(null);
  const searchSeq = useRef(0);

  const ready = dependencyKey !== null;

  useEffect(() => {
    if (!ready) return;
    let cancelled = false;
    setOptions(_LOADING);
    loader()
      .then((rows) => {
        if (cancelled) return;
        const safe = Array.isArray(rows) ? rows : [];
        setBaseOptions(safe);
        setOptions(safe);
      })
      .catch((err) => {
        if (cancelled) return;
        const msg =
          err && typeof err === 'object' && 'message' in err
            ? String((err as { message?: string }).message ?? 'Failed to load')
            : 'Failed to load';
        setOptions({ error: msg });
      });
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ready, reloadKey]);

  useEffect(() => {
    if (!searchLoader) return;
    const q = query.trim();
    const seq = ++searchSeq.current;
    if (!q) {
      setOptions(baseOptions);
      return;
    }
    const t = setTimeout(() => {
      searchLoader(q)
        .then((rows) => {
          if (seq !== searchSeq.current) return; // superseded
          setOptions(Array.isArray(rows) ? rows : []);
        })
        .catch(() => {
          if (seq !== searchSeq.current) return;
          // Degrade to the base page — never a broken popover mid-typing.
          setOptions(baseOptions);
        });
    }, 250);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [query, searchLoader, baseOptions]);

  const list = Array.isArray(options) ? options : [];
  const selected = useMemo(() => {
    if (chosen && chosen.id === value) return chosen;
    return Array.isArray(options)
      ? options.find((o) => o.id === value) ?? null
      : null;
  }, [options, value, chosen]);

  const triggerLabel = !ready
    ? 'Pick the prerequisite first'
    : selected
    ? selected.label
    : placeholder;

  return (
    // `modal` is REQUIRED, not cosmetic (fixed 2026-08-25). Radix Dialog is
    // modal by default, which wraps the dialog in react-remove-scroll — that
    // blocks wheel/touch scrolling everywhere EXCEPT the dialog's own subtree.
    // PopoverContent is portaled to document.body, i.e. OUTSIDE that subtree,
    // so the list rendered a scrollbar but the wheel event was swallowed:
    // inside any modal (New Account, Create Lead, Opportunity Quick Create) a
    // long list was unscrollable and only the first ~7 rows were reachable.
    // A modal Popover mounts its own scroll lock LAST, which whitelists its own
    // content and hands scrolling back. Latent since this component was
    // written; Industry (33 rows) was simply the first list long enough to
    // need scrolling — Region has 4, Service Offering 3.
    <Popover open={open} onOpenChange={setOpen} modal>
      <PopoverTrigger asChild>
        <button
          type="button"
          role="combobox"
          aria-expanded={open}
          disabled={disabled || !ready}
          data-testid={testid}
          className={cn(
            'flex h-10 w-full items-center justify-between gap-2 rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none transition-colors',
            'hover:border-primary/30 focus:ring-2 focus:ring-ring disabled:cursor-not-allowed disabled:opacity-60',
            !selected && 'text-muted-foreground',
            className,
          )}
        >
          <span className="truncate">{triggerLabel}</span>
          <span className="flex shrink-0 items-center gap-1">
            {clearable && selected && ready && !disabled && (
              // Not a <button> — nesting a button inside the trigger button is
              // invalid HTML. A role="button" span with stopped propagation
              // clears the value without opening the popover.
              <span
                role="button"
                tabIndex={-1}
                aria-label="Clear selection"
                title="Clear selection"
                onPointerDown={(e) => e.stopPropagation()}
                onClick={(e) => { e.stopPropagation(); e.preventDefault(); setChosen(null); onChange('', null); }}
                className="rounded p-0.5 text-muted-foreground hover:bg-accent hover:text-foreground"
              >
                <X className="h-3.5 w-3.5" />
              </span>
            )}
            {options === _LOADING ? (
              <Loader2 className="h-4 w-4 animate-spin text-muted-foreground" />
            ) : !Array.isArray(options) ? (
              <AlertCircle className="h-4 w-4 text-destructive" />
            ) : (
              <ChevronDown className="h-4 w-4 text-muted-foreground" />
            )}
          </span>
        </button>
      </PopoverTrigger>
      <PopoverContent
        // z-[70] lifts above z-50 modals (Leads Create Lead, Settings Add)
        // so the dropdown never gets hidden behind another layer.
        //
        // side="bottom" forces the popover to open below the trigger; with
        // avoidCollisions (default true) it still flips when there's truly
        // no room. Inline maxHeight binds the popover to the remaining
        // viewport space via Radix's CSS variable, with a sane fallback
        // so internal scroll handles any overflow instead of bleeding past
        // the modal's frame.
        className="z-[70] w-[--radix-popover-trigger-width] overflow-hidden p-0 flex flex-col"
        align="start"
        side="bottom"
        sideOffset={6}
        collisionPadding={12}
        style={{
          maxHeight: 'min(320px, var(--radix-popover-content-available-height, 320px))',
        }}
      >
        <Command shouldFilter={!searchLoader} className="flex-1 overflow-hidden">
          <CommandInput
            placeholder="Type to search…"
            value={query}
            onValueChange={setQuery}
          />
          <CommandList className="max-h-none flex-1 overflow-y-auto">
            {!Array.isArray(options) ? (
              <div className="flex items-center gap-2 px-3 py-6 text-xs text-muted-foreground">
                {options === _LOADING ? (
                  <>
                    <Loader2 className="h-3 w-3 animate-spin" /> Loading…
                  </>
                ) : (
                  <>
                    <AlertCircle className="h-3 w-3 text-destructive" /> {options.error}
                  </>
                )}
              </div>
            ) : list.length === 0 ? (
              <CommandEmpty>{emptyMessage}</CommandEmpty>
            ) : (
              <CommandGroup>
                {list.map((opt) => (
                  <CommandItem
                    key={opt.id}
                    value={`${opt.label} ${opt.hint ?? ''} ${opt.id}`}
                    onSelect={() => {
                      setChosen(opt);
                      onChange(opt.id, opt);
                      setOpen(false);
                    }}
                    className="flex items-center gap-2"
                  >
                    <Check
                      className={cn(
                        'h-4 w-4 shrink-0',
                        value === opt.id ? 'opacity-100 text-primary' : 'opacity-0',
                      )}
                    />
                    <div className="min-w-0 flex-1">
                      <p className="truncate text-sm">{opt.label}</p>
                      {opt.hint && (
                        <p className="truncate text-xs text-muted-foreground">{opt.hint}</p>
                      )}
                    </div>
                  </CommandItem>
                ))}
              </CommandGroup>
            )}
          </CommandList>
          {onAddNew && (
            <div className="border-t border-border p-1">
              <button
                type="button"
                onClick={() => {
                  setOpen(false);
                  onAddNew();
                }}
                className="flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-sm text-primary hover:bg-primary/10"
              >
                <Plus className="h-3.5 w-3.5" />
                {addNewLabel}
              </button>
            </div>
          )}
        </Command>
      </PopoverContent>
    </Popover>
  );
};
