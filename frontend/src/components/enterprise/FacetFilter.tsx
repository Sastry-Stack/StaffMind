/**
 * FacetFilter — a labeled categorical quick-filter for a grid column
 * (status, stage, owner, …). Server-driven: the grid round-trips the selected
 * value(s) to the backend.
 *
 * Two shapes, one value convention (a comma-joined string; '' = no filter):
 *   • MULTI (default) — a popover checklist; check several values to filter by
 *     any of them (the backend applies `col IN (...)`). Trigger shows the count.
  *   • SINGLE (`config.multi === false`) — a one-value Select, for filters the
 *     backend can only take one value for (e.g. a boolean has/has-not facet).
 *
 * The checklist body (`FacetValueList`) is exported so the DataTable header
 * funnel reuses the EXACT same control (one canonical multi-select — CLAUDE.md
 * rule 12).
 */
import { useState, type ReactNode } from 'react';
import { ListFilter, Check } from 'lucide-react';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import {
  Select, SelectContent, SelectItem, SelectTrigger, SelectValue,
} from '@/components/ui/select';
import { cn } from '@/lib/utils';
import { POPOVER_FIT, popoverMaxHeight } from './popoverFit';

export interface FacetOption {
  value: string;
  label: string;
}

export interface FacetConfig {
  /** Query key the grid forwards to fetchPage (e.g. 'status', 'stage'). */
  key: string;
  /** Toolbar label + accessible name — also what the Filters picker
   *  checkbox list shows, regardless of which control renders below. */
  label: string;
  /** Label for the "no filter" option (default `All ${label}`). */
  allLabel?: string;
  /** Filter values. Ignored when `render` is provided. */
  options: FacetOption[];
  /** Set false to force a SINGLE-select dropdown (e.g. a boolean facet the
   *  backend can only take one value for). Default = multi-select. */
  multi?: boolean;
  /** Custom control instead of the default select/popover — e.g. a searchable
   *  EntityPicker. When set, `options`/`multi` are unused for rendering. */
  render?: (value: string, onChange: (v: string) => void) => ReactNode;
  /** The BODY of this facet's column-header funnel, without a popover of its
   *  own — `DataTable`'s `HeaderFilter` supplies that.
   *
   *  Why this is separate from `render` above: `render` returns a complete
   *  TOOLBAR control, and the ones that exist (AmountFacet, the entity picker)
   *  own their trigger button and their own Popover. Mounting one inside the
   *  header funnel's popover would nest a popover in a popover.
   *
   *  Set it and the column gets a funnel whatever its type — which is what
   *  lets text, money and date columns have one at all. Without it a column
   *  can only be filtered if the facet carries an enumerated `options` list,
   *  which is why every text, money and date column in the product was
   *  sort-only. */
  headerBody?: (value: string, onChange: (v: string) => void) => ReactNode;
  /** Short summary of an active value for the funnel's tooltip, e.g.
   *  `contains "acme"`. Falls back to a generic "Filtered by <label>". */
  summarize?: (value: string) => string;
}

//: Radix Select cannot hold '' as an item value — it reserves the empty string
//: for "nothing selected", which renders the placeholder rather than a row the
//: user can click. The "All …" row therefore carries this sentinel and is
//: mapped back to '' at the boundary, so the value convention below is
//: unchanged for every caller.
const ALL_SENTINEL = '__all__';

// Value convention shared with the header funnel: a comma-joined string.
export const splitCsv = (v: string): string[] => (v ? v.split(',').filter(Boolean) : []);
export const toggleCsv = (v: string, val: string): string => {
  const set = splitCsv(v);
  const next = set.includes(val) ? set.filter((x) => x !== val) : [...set, val];
  return next.join(',');
};

/** The shared checklist body — an "All" clear row + one check row per value.
 *  Used by both the toolbar FacetFilter and the DataTable header funnel. */
export const FacetValueList = ({
  options, value, onChange, allLabel,
}: {
  options: FacetOption[];
  /** Comma-joined selection. */
  value: string;
  onChange: (v: string) => void;
  allLabel: string;
}) => {
  const selected = splitCsv(value);
  return (
    <div className="max-h-72 overflow-auto">
      <FacetRow label={allLabel} active={selected.length === 0} onClick={() => onChange('')} />
      {options.map((o) => (
        <FacetRow
          key={o.value}
          label={o.label}
          active={selected.includes(o.value)}
          onClick={() => onChange(toggleCsv(value, o.value))}
        />
      ))}
    </div>
  );
};

const FacetRow = ({ label, active, onClick }: { label: string; active: boolean; onClick: () => void }) => (
  <button
    type="button"
    onClick={onClick}
    className={`flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-sm normal-case tracking-normal hover:bg-accent ${
      active ? 'font-medium text-foreground' : 'text-muted-foreground'
    }`}
  >
    <span className="flex h-3.5 w-3.5 shrink-0 items-center justify-center">
      {active && <Check className="h-3.5 w-3.5 text-primary" />}
    </span>
    <span className="truncate">{label}</span>
  </button>
);

export const FacetFilter = ({
  config,
  value,
  onChange,
}: {
  config: FacetConfig;
  value: string;
  onChange: (v: string) => void;
}) => {
  const allLabel = config.allLabel || `All ${config.label}`;

  // Draft + open state for the buffered multi-select checklist further down.
  //
  // Declared HERE, above the single-select early return, because hooks must
  // run in the same order on every render — a `useState` after that `return`
  // would be skipped whenever `multi === false` and React would see the hook
  // count change between two renders of the same component.
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState(value);
  const onOpenChange = (o: boolean) => {
    if (o) {
      setDraft(value);           // seed from what is actually applied
      setOpen(true);
    } else {
      setOpen(false);
      if (draft !== value) onChange(draft);   // apply once, on close
    }
  };


  // SINGLE-select: one value only, rendered with the SAME shadcn Select the
  // rest of the product uses. It was a native <select>, which draws the
  // operating system's own menu — so this one toolbar control ignored the
  // theme (and dark mode) while sitting beside popovers that followed it.
  //
  // Radix uses '' for "no value selected", which would render the placeholder
  // instead of a pickable row, so the clear option carries a sentinel value
  // and is translated back to '' on the way out.
  if (config.multi === false) {
    return (
      <Select
        value={value || ALL_SENTINEL}
        onValueChange={(v) => onChange(v === ALL_SENTINEL ? '' : v)}
      >
        <SelectTrigger
          aria-label={config.label}
          className={cn(
            'h-9 w-auto min-w-[150px] gap-2 rounded-lg text-sm',
            value ? 'border-primary/50 text-foreground' : 'text-muted-foreground',
          )}
        >
          <ListFilter className="h-4 w-4 shrink-0 text-muted-foreground" />
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          <SelectItem value={ALL_SENTINEL}>{allLabel}</SelectItem>
          {config.options.map((o) => (
            <SelectItem key={o.value} value={o.value}>{o.label}</SelectItem>
          ))}
        </SelectContent>
      </Select>
    );
  }

  // CUSTOM BODY (text contains, a date range) — the facet brings its own
  // control rather than a list of values.
  //
  // Without this branch these facets fell through to the checklist below,
  // which builds itself from `config.options` — and a text or date filter has
  // none. The toolbar therefore showed "All Opportunity" and nothing else: a
  // filter that opened, offered one dead row, and could not filter. The same
  // facets worked in the COLUMN HEADER, because that funnel already knew how
  // to mount `headerBody`; the toolbar never learned.
  //
  // Mounting the same body keeps one control per filter (rule 12): the header
  // funnel and the toolbar are two doors onto it, not two implementations.
  if (config.headerBody) {
    const active = !!value;
    const summary = active ? config.summarize?.(value) : undefined;
    return (
      <Popover open={open} onOpenChange={(o) => setOpen(o)}>
        <PopoverTrigger asChild>
          <button
            type="button"
            aria-label={config.label}
            title={summary ? `${config.label}: ${summary}` : config.label}
            className={`inline-flex h-9 max-w-[18rem] items-center gap-1.5 rounded-lg border px-3 text-sm outline-none focus:ring-2 focus:ring-ring ${
              active ? 'border-primary/50 text-foreground' : 'border-input text-muted-foreground'
            }`}
          >
            <ListFilter className="h-4 w-4 shrink-0" />
            <span className="shrink-0">{config.label}</span>
            {/* The active value on the button, so a filter you cannot see the
                effect of is still legible without opening it. */}
            {summary && (
              <span className="ml-0.5 truncate font-semibold text-primary">{summary}</span>
            )}
          </button>
        </PopoverTrigger>
        <PopoverContent
          align="start"
          {...POPOVER_FIT}
          className="flex w-64 flex-col overflow-y-auto p-1"
          style={popoverMaxHeight()}
        >
          <p className="px-2 py-1 text-xs font-medium text-muted-foreground">{config.label}</p>
          {/* `onChange` passed straight through, NOT wrapped in a close.
              Closing on change looks tidier until you pick "Custom..." on a
              date range: that emits a change with no dates yet, so the
              popover would shut before you could type them. The header
              funnel passes it through for the same reason; clicking away or
              Escape closes, as everywhere else. */}
          {config.headerBody(value, onChange)}
        </PopoverContent>
      </Popover>
    );
  }

  // MULTI-select: a popover checklist. Trigger shows the active count.
  //
  // BUFFERED, like the identical checklist in the column-header funnel.
  // It used to hand `onChange` straight to the list, so every tick was a
  // separate refetch: choosing eleven owners fired ELEVEN requests, each
  // carrying one more id than the last, and unticking them fired eleven more
  // on the way back down. Every one returned 200 — the failure showed up as
  // "Backend timed out" toasts from the client's own timeout, as later
  // requests queued behind the storm. Buffering makes it one request.
  const count = splitCsv(value).length;
  return (
    <Popover open={open} onOpenChange={onOpenChange}>
      <PopoverTrigger asChild>
        <button
          type="button"
          aria-label={config.label}
          title={config.label}
          className={`inline-flex h-9 items-center gap-1.5 rounded-lg border px-3 text-sm outline-none focus:ring-2 focus:ring-ring ${
            count > 0 ? 'border-primary/50 text-foreground' : 'border-input text-muted-foreground'
          }`}
        >
          <ListFilter className="h-4 w-4" />
          {config.label}
          {count > 0 && (
            <span className="ml-0.5 inline-flex min-w-[1.25rem] items-center justify-center rounded-full bg-primary/15 px-1.5 text-xs font-semibold tabular-nums text-primary">
              {count}
            </span>
          )}
        </button>
      </PopoverTrigger>
      <PopoverContent
        align="start"
        {...POPOVER_FIT}
        className="flex w-52 flex-col overflow-y-auto p-1"
        style={popoverMaxHeight()}
      >
        <p className="px-2 py-1 text-xs font-medium text-muted-foreground">{config.label}</p>
        <FacetValueList options={config.options} value={draft} onChange={setDraft} allLabel={allLabel} />
        {/* Same Apply / Clear footer as the header funnel — the affordance
            that says the ticks are not live yet. Closing still applies, so
            dismissing does the obvious thing rather than discarding them. */}
        <div className="mt-2 flex items-center justify-end gap-2 border-t border-border pt-2">
          <button
            type="button"
            onClick={() => { setDraft(''); onChange(''); setOpen(false); }}
            className="rounded-lg px-2.5 py-1.5 text-sm text-muted-foreground hover:bg-accent hover:text-foreground"
          >
            Clear
          </button>
          <button
            type="button"
            onClick={() => { onChange(draft); setOpen(false); }}
            className="rounded-lg bg-primary px-3 py-1.5 text-sm font-medium text-primary-foreground hover:bg-primary/90"
          >
            Apply{splitCsv(draft).length > 0 ? ` (${splitCsv(draft).length})` : ''}
          </button>
        </div>
      </PopoverContent>
    </Popover>
  );
};

export default FacetFilter;
