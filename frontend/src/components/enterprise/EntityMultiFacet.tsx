import { useCallback, useEffect, useRef, useState } from 'react';
import { Check, Loader2, Search, X } from 'lucide-react';

import { splitCsv } from './FacetFilter';
import { cn } from '@/lib/utils';

export interface EntityOption {
  value: string;
  label: string;
}

const labelCache = new Map<string, string>();

export const rememberLabels = (options: EntityOption[]) => {
  options.forEach((o) => { if (o.label) labelCache.set(o.value, o.label); });
};

export const describeSelection = (value: string, noun = 'account'): string => {
  const ids = splitCsv(value);
  if (!ids.length) return '';
  const named = ids.map((id) => labelCache.get(id)).filter(Boolean) as string[];
  if (named.length === ids.length && ids.length <= 3) return named.join(', ');
  return `${ids.length} ${noun}${ids.length === 1 ? '' : 's'}`;
};

export const EntityMultiFacet = ({
  value, onChange, search, resolve, placeholder = 'Search…', emptyLabel = 'No matches.',
  immediate = false,
}: {
  value: string;
  onChange: (v: string) => void;
  search: (query: string) => Promise<EntityOption[]>;
  resolve?: (ids: string[]) => Promise<EntityOption[]>;
  placeholder?: string;
  emptyLabel?: string;
  immediate?: boolean;
}) => {
  const [draft, setDraft] = useState(value);
  const [query, setQuery] = useState('');
  const [options, setOptions] = useState<EntityOption[]>([]);
  const [loading, setLoading] = useState(false);
  const [, forceRender] = useState(0);
  const seq = useRef(0);

  useEffect(() => { setDraft(value); }, [value]);

  useEffect(() => {
    const mine = ++seq.current;
    setLoading(true);
    const t = setTimeout(() => {
      search(query.trim())
        .then((rows) => {
          if (mine !== seq.current) return;
          rememberLabels(rows);
          setOptions(rows);
        })
        .catch(() => { if (mine === seq.current) setOptions([]); })
        .finally(() => { if (mine === seq.current) setLoading(false); });
    }, 250);
    return () => clearTimeout(t);
  }, [query, search]);

  useEffect(() => {
    const unknown = splitCsv(draft).filter((id) => !labelCache.has(id));
    if (!unknown.length || !resolve) return;
    let cancelled = false;
    resolve(unknown)
      .then((rows) => {
        if (cancelled) return;
        rememberLabels(rows);
        forceRender((n) => n + 1);
      })
      .catch(() => {});
    return () => { cancelled = true; };
  }, [draft, resolve]);

  const selectedIds = splitCsv(draft);
  const toggle = useCallback((id: string) => {
    const ids = splitCsv(draft);
    const next = (ids.includes(id) ? ids.filter((x) => x !== id) : [...ids, id]).join(',');
    setDraft(next);
    if (immediate) onChange(next);
  }, [draft, immediate, onChange]);

  const pinned: EntityOption[] = selectedIds.map((id) => ({
    value: id, label: labelCache.get(id) ?? '…',
  }));
  const rest = options.filter((o) => !selectedIds.includes(o.value));

  return (
    <div className="flex flex-col">
      <div className="relative px-1 pb-1">
        <Search className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
        <input
          autoFocus
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder={placeholder}
          aria-label={placeholder}
          className="w-full rounded-md border border-border bg-background py-1.5 pl-8 pr-7 text-sm outline-none focus:border-primary"
        />
        {loading && (
          <Loader2 className="absolute right-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 animate-spin text-muted-foreground" />
        )}
      </div>

      <div className="max-h-56 overflow-y-auto">
        {pinned.map((o) => (
          <Row key={o.value} label={o.label} active onClick={() => toggle(o.value)} />
        ))}
        {pinned.length > 0 && rest.length > 0 && (
          <div className="my-1 border-t border-border" />
        )}
        {rest.map((o) => (
          <Row key={o.value} label={o.label} active={false} onClick={() => toggle(o.value)} />
        ))}
        {!loading && !pinned.length && !rest.length && (
          <p className="px-2 py-3 text-center text-xs text-muted-foreground">{emptyLabel}</p>
        )}
      </div>

      {immediate ? (
        selectedIds.length > 0 && (
          <div className="mt-1 flex items-center justify-end border-t border-border px-1 pt-1">
            <button
              type="button"
              onClick={() => { setDraft(''); onChange(''); }}
              className="rounded px-2 py-1 text-xs text-muted-foreground hover:bg-accent hover:text-foreground"
            >
              Clear
            </button>
          </div>
        )
      ) : (
        <div className="mt-1 flex items-center justify-between border-t border-border px-1 pt-1">
          <button
            type="button"
            onClick={() => { setDraft(''); onChange(''); }}
            className="rounded px-2 py-1 text-xs text-muted-foreground hover:bg-accent hover:text-foreground"
          >
            Clear
          </button>
          <button
            type="button"
            onClick={() => onChange(draft)}
            className="rounded bg-primary px-3 py-1 text-xs font-semibold text-primary-foreground hover:opacity-90"
          >
            Apply{selectedIds.length ? ` (${selectedIds.length})` : ''}
          </button>
        </div>
      )}
    </div>
  );
};

const Row = ({ label, active, onClick }: {
  label: string; active: boolean; onClick: () => void;
}) => (
  <button
    type="button"
    onClick={onClick}
    aria-pressed={active}
    className={cn(
      'flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-sm normal-case tracking-normal hover:bg-accent',
      active ? 'font-medium text-foreground' : 'text-muted-foreground',
    )}
  >
    <span className="flex h-3.5 w-3.5 shrink-0 items-center justify-center">
      {active ? <Check className="h-3.5 w-3.5 text-primary" /> : (
        <span className="h-3 w-3 rounded-sm border border-muted-foreground/40" />
      )}
    </span>
    <span className="truncate">{label}</span>
    {active && <X className="ml-auto h-3 w-3 shrink-0 text-muted-foreground" />}
  </button>
);
