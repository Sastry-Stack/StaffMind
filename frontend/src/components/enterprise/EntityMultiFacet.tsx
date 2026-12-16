/**
 * EntityMultiFacet — search, tick several, apply. For a filter whose values
 * are a table rather than an enum.
 *
 * `FacetValueList` already covers every enumerable column (status, stage,
 * owner, region, …): it renders the whole list as a checklist. Account cannot
 * work that way — an org has thousands, so the list has to be SEARCHED rather
 * than scrolled, which is why the Account column shipped as a free-text
 * "contains" box and could only ever hold one answer.
 *
 * Two behaviours here are the whole point, and both are easy to get wrong:
 *
 *   * TICKED ROWS STAY VISIBLE. Search is a lens over the options, never over
 *     the selection. Tick Ridgeline, type "brightwater", and Ridgeline is
 *     still listed and still removable — otherwise the only way to see what
 *     you had chosen is to clear the search and hope.
 *   * LABELS ARE REMEMBERED. The value is a list of IDS, and a restored saved
 *     view starts with ids and no rows. Every label this component has ever
 *     seen is cached, and `resolve` fetches the ones it has not, so a view
 *     reopens saying "Ridgeline, Brightwater" rather than two UUIDs.
 *
 * Buffered like the checklist: ticks accumulate and apply on Apply, so picking
 * three accounts costs one refetch rather than three (and the table does not
 * remount underneath the open popover after every click).
 *
 * `immediate` turns that off for the one caller that is NOT a popover. In a
 * dialog there is no menu to close and no refetch to batch — the commit is the
 * dialog's own button — so the buffer has nothing to buffer against, and the
 * Apply footer becomes a button that visibly does nothing while silently
 * being the only thing that makes a tick count. Ticking somebody and pressing
 * Share would drop them and answer "choose at least one person" with that
 * person ticked on screen. Immediate mode commits on the tick and drops Apply.
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { Check, Loader2, Search, X } from 'lucide-react';

import { splitCsv } from './FacetFilter';
import { cn } from '@/lib/utils';

export interface EntityOption {
  value: string;
  label: string;
}

/** Labels survive remounts of the popover, which happens on every refetch. */
const labelCache = new Map<string, string>();

export const rememberLabels = (options: EntityOption[]) => {
  options.forEach((o) => { if (o.label) labelCache.set(o.value, o.label); });
};

/** What a funnel tooltip should say for an applied value. Exported because it
 *  is the rule, not markup — the grids pass it as `summarize`. */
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
  /** Comma-joined ids. '' = no filter. */
  value: string;
  onChange: (v: string) => void;
  /** Type-ahead. Called with '' on open for an initial page. */
  search: (query: string) => Promise<EntityOption[]>;
  /** Labels for ids we have never rendered — a restored saved view. */
  resolve?: (ids: string[]) => Promise<EntityOption[]>;
  placeholder?: string;
  emptyLabel?: string;
  /** Commit each tick straight away and render no Apply. For an inline list
   *  inside a dialog, where a buffered Apply is a dead-looking button. */
  immediate?: boolean;
}) => {
  const [draft, setDraft] = useState(value);
  const [query, setQuery] = useState('');
  const [options, setOptions] = useState<EntityOption[]>([]);
  const [loading, setLoading] = useState(false);
  const [, forceRender] = useState(0);
  const seq = useRef(0);

  // Re-seed if the applied value changes under us (Clear from the toolbar).
  useEffect(() => { setDraft(value); }, [value]);

  // Type-ahead, debounced. A sequence guard drops out-of-order responses —
  // without it a slow "a" can land after a fast "acme" and replace it.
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

  // Fill in names for ids we hold but have never seen rendered.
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
    // Derived from `draft` rather than the functional updater on purpose: the
    // parent has to be told the new value, and an updater that calls out to a
    // parent is impure (StrictMode runs it twice).
    if (immediate) onChange(next);
  }, [draft, immediate, onChange]);

  // Ticked rows FIRST and always, then the search results minus those already
  // shown. This is what keeps a selection visible while you search for the
  // next one.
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

      {/* Same footer shape as the enumerated checklist, for the same reason:
          ticks are buffered, so without a visible Apply the only way to commit
          is to click away and hope. Immediate mode has already committed, so
          it shows Clear alone — and only once there is something to clear,
          rather than a permanent empty bar under the list. */}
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
