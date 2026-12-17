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
  hint?: string | null;
  currency?: string | null;
  regionId?: string | null;
};

type Props = {
  value: string;
  onChange: (id: string, opt: EntityOption | null) => void;
  loader: () => Promise<EntityOption[]>;
  placeholder?: string;
  disabled?: boolean;
  emptyMessage?: string;
  dependencyKey?: string | null;
  reloadKey?: unknown;
  className?: string;
  testid?: string;
  onAddNew?: () => void;
  addNewLabel?: string;
  clearable?: boolean;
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
          if (seq !== searchSeq.current) return;
          setOptions(Array.isArray(rows) ? rows : []);
        })
        .catch(() => {
          if (seq !== searchSeq.current) return;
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
