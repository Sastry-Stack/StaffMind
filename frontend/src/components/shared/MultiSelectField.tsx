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
  value: string[];
  onChange: (ids: string[]) => void;
  options: EntityOption[];
  placeholder?: string;
  disabled?: boolean;
  loading?: boolean;
  error?: string | null;
  emptyMessage?: string;
  maxChips?: number;
  className?: string;
  testid?: string;
  contentClassName?: string;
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

  const chosen = useMemo(() => {
    const byId = new Map(options.map((o) => [o.id, o]));
    return value.map((id) => byId.get(id)).filter((o): o is EntityOption => !!o);
  }, [options, value]);

  const toggle = (id: string) =>
    onChange(value.includes(id) ? value.filter((x) => x !== id) : [...value, id]);

  const shown = chosen.slice(0, maxChips);
  const overflow = chosen.length - shown.length;

  return (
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
