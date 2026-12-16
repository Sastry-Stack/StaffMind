/**
 * DataTable — the one dense, enterprise table.
 *
 * A thin, typed table with a sticky header, right-alignable numeric columns,
 * row click-through, and built-in loading / empty / error rendering (via the
 * DS state primitives). Pagination is SERVER-driven only — this component
 * never caps or slices rows client-side (Wave-1 hard rule: server pagination
 * always). Pass a `pagination` prop to render page controls; omit it for a
 * simple full-list table.
 *
 * Presentational: it renders the rows you give it and calls back for page
 * changes; it does not fetch, sort, or filter server data itself.
 */
import * as React from 'react';
import { ChevronLeft, ChevronRight, ChevronUp, ChevronDown, ChevronsUpDown, Filter } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import { cn } from '@/lib/utils';
import { POPOVER_FIT, popoverMaxHeight } from './popoverFit';
import { EmptyState, ErrorState, LoadingState } from './states';
import { FacetValueList, splitCsv } from './FacetFilter';

export interface Column<T> {
  /** Stable key. */
  key: string;
  header: React.ReactNode;
  /** Cell renderer. */
  cell: (row: T, index: number) => React.ReactNode;
  align?: 'left' | 'right' | 'center';
  /** Tailwind width class (e.g. "w-32"). */
  width?: string;
  /** Default column width in px. Bounds the cell so long content truncates to a
   *  single line (pair with a `truncate` + `title` cell for the ellipsis + full
   *  value on hover). The drag-to-resize handle overrides this per user. */
  maxWidthPx?: number;
  /** Hide on small screens (alias for hideBelow='md'). */
  hideOnMobile?: boolean;
  /** Progressive responsive hiding: the column is hidden BELOW this breakpoint
   *  and shown at/above it. Lets secondary columns drop as the viewport narrows
   *  so the essential (unset) columns stay visible without horizontal scroll.
   *  'lg' = hide under ~1024px, 'xl' = hide under ~1280px. */
  hideBelow?: 'sm' | 'md' | 'lg' | 'xl';
  /** Hidden by default in the column chooser (until the user opts in via
   *  Columns). Distinct from `hideBelow` (responsive) — this trims a busy grid
   *  to its most-useful fields on first visit, on ALL screen sizes. The user's
   *  stored choice always wins; this only seeds the default. Never set it on
   *  the first (identity-anchor) column — that one is always shown. */
  defaultHidden?: boolean;
  className?: string;
  /** Server sort key for this column. When set (and onSort given), the header
   *  becomes a clickable asc/desc toggle. Sorting is SERVER-driven. */
  sortKey?: string;
  /** Server-side value filter for this column's header funnel. Names the facet
   *  key whose options drive the header's filter dropdown. Optional — a column
   *  whose `key` already matches a supplied facet key auto-wires without this.
   *  Filtering is SERVER-driven (the same facet the toolbar Filters use). */
  filterKey?: string;
  /** The API response FIELD this column displays, e.g. 'total_open_tcv' for a
   *  column keyed 'tcv'. Set it and the column joins the export: hiding it in
   *  the Columns chooser drops it from the downloaded file too (FR-B-04 — the
   *  export matches the screen). `key` cannot serve this purpose: keys are
   *  short display handles ('tcv', 'opps', 'created') and `cell` returns React
   *  nodes, neither of which the server can resolve to a field. Columns with
   *  no `exportField` (actions, composite badges) simply never export.
   *
   *  An ARRAY when one on-screen column composes several fields — Contacts'
   *  "Name" renders `first_name + last_name`, and a spreadsheet wants those as
   *  two sortable columns rather than one glued string. */
  exportField?: string | string[];
}

export interface SortState {
  key: string;
  order: 'asc' | 'desc';
}

export interface Pagination {
  page: number;
  pageSize: number;
  total: number;
  onPageChange: (page: number) => void;
}

export interface DataTableProps<T> {
  columns: Column<T>[];
  rows: T[];
  rowKey: (row: T, index: number) => string;
  onRowClick?: (row: T) => void;
  /** Row-selection (leading checkbox column). When set, a header checkbox
   *  toggles all rows on the current page and each row gets its own box.
   *  Selection is by rowKey — stable across server pages. */
  selectable?: boolean;
  selectedKeys?: Set<string>;
  onToggleRow?: (key: string) => void;
  onTogglePage?: (keys: string[], allSelected: boolean) => void;
  /** State overrides — when set, replace the table body with the state UI. */
  loading?: boolean;
  error?: string | null;
  onRetry?: () => void;
  /** Empty-state copy. */
  emptyTitle?: string;
  emptyMessage?: string;
  /** Server pagination controls. */
  pagination?: Pagination;
  /** Current server sort. */
  sort?: SortState | null;
  /** Called with a column's sortKey when its header is clicked. */
  onSort?: (sortKey: string) => void;
  /** Per-column header filter (funnel). Options + current selections + change
   *  handler for the SERVER-side facets, keyed by facet key. A column shows a
   *  funnel when it declares `filterKey` (or its `key` matches an entry here)
   *  AND that key has options. Optional — omit for grids with no facets. */
  facetOptions?: Record<string, FacetOption[]>;
  facetValues?: Record<string, string>;
  facetLabels?: Record<string, string>;
  /** Custom funnel bodies by facet key — what lets a text / money / date
   *  column have a header filter at all. Supplied by EntityGrid from each
   *  facet's `headerBody`. */
  headerBodies?: Record<string, (value: string, onChange: (v: string) => void) => React.ReactNode>;
  /** Tooltip summaries by facet key, for an ACTIVE value. */
  headerSummaries?: Record<string, (value: string) => string>;
  onFacetChange?: (key: string, value: string) => void;
  /** Compact row height. */
  dense?: boolean;
  /** Scopes the persisted column-width key (per user, so two accounts on one
   *  browser don't share widths). Usually the user id; falls back to global
   *  when unset. */
  storageScope?: string;
  className?: string;
}

export interface FacetOption { value: string; label: string }

// The header funnel — opens a popover of the facet's values; checking values
// drives the SAME server-side facet the toolbar Filters use (one brain, one
// canonical multi-select body `FacetValueList`). Multi-select: the badge shows
// how many values are active.
//
// Selections are BUFFERED in a local draft and applied ONCE when the popover
// closes. The funnel lives inside the table header, and applying a filter
// refetches → the table (and this popover) briefly unmounts to a loading
// state; buffering lets the user tick several values in one open without the
// popover closing out from under them (and avoids a refetch per click).
function HeaderFilter({ label, options, value, onChange, body, summary }: {
  label: string;
  options: FacetOption[];
  value: string;
  onChange: (v: string) => void;
  /** A custom body for columns whose filter is not a list of values — text,
   *  money, dates. Supplied by the facet via `FacetConfig.headerBody`. When
   *  absent the funnel renders the enumerated checklist as it always has.
   *
   *  A custom body manages its own buffering and calls `onChange` when it is
   *  ready to apply, so it is NOT routed through the draft below — that draft
   *  exists for the checklist, where buffering several ticks into one refetch
   *  is the whole point. */
  body?: (value: string, onChange: (v: string) => void) => React.ReactNode;
  /** Summary of an active value for the tooltip (e.g. `contains "acme"`). */
  summary?: (value: string) => string;
}) {
  const [open, setOpen] = React.useState(false);
  const [draft, setDraft] = React.useState(value);
  // A list filter counts its ticks; anything else is simply on or off, so a
  // non-empty value counts as one.
  const count = body ? (value ? 1 : 0) : splitCsv(value).length;
  const onOpenChange = (o: boolean) => {
    if (o) {
      setDraft(value);   // seed the draft from the applied value
      setOpen(true);
    } else {
      setOpen(false);
      // Only the checklist applies-on-close. A custom body owns its own apply
      // (TextFilterBody applies on Enter and on blur); pushing `draft` here
      // too would write a stale value back over what it just applied.
      if (!body && draft !== value) onChange(draft);
    }
  };
  return (
    <Popover open={open} onOpenChange={onOpenChange}>
      <PopoverTrigger asChild>
        <button
          type="button"
          onClick={(e) => e.stopPropagation()}
          aria-label={`Filter by ${label}`}
          title={
            count
              ? (summary?.(value) ? `${label}: ${summary(value)}` : `Filtered by ${label}`)
              : `Filter by ${label}`
          }
          className={cn(
            'inline-flex h-5 shrink-0 items-center justify-center gap-0.5 rounded px-0.5 transition-colors hover:bg-accent hover:text-foreground',
            count ? 'text-primary' : 'text-muted-foreground/50',
          )}
        >
          <Filter className={cn('h-3 w-3', count && 'fill-current')} />
          {count > 0 && <span className="text-[10px] font-semibold tabular-nums">{count}</span>}
        </button>
      </PopoverTrigger>
      <PopoverContent
        align="start"
        {...POPOVER_FIT}
        className={cn('flex flex-col overflow-y-auto p-1', body ? 'w-60' : 'w-52')}
        style={popoverMaxHeight()}
        onClick={(e) => e.stopPropagation()}
      >
        <p className="px-2 py-1 text-xs font-medium normal-case tracking-normal text-muted-foreground">Filter · {label}</p>
        {body ? body(value, onChange) : (
          <>
            <FacetValueList options={options} value={draft} onChange={setDraft} allLabel={`All ${label}`} />
            {/* Apply / Clear, matching AmountFacet's footer.
                The checklist buffers its ticks so that choosing three values
                costs one refetch rather than three (and so the table does not
                remount under the open popover after every click). That part
                is right — what was missing was any SIGN of it. With no
                footer, the only way to commit was to click away, which is the
                one gesture a user reads as "cancel": they ticked three boxes,
                saw nothing happen, and had to discover that dismissing the
                popover was the confirm.
                Closing still applies, deliberately — now that the button
                says what is going on, dismissing should do the obvious thing
                rather than throw the ticks away. The count on the button is
                what makes each individual tick visibly land. */}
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
          </>
        )}
      </PopoverContent>
    </Popover>
  );
}

const alignClass = (a?: Column<unknown>['align']) =>
  a === 'right' ? 'text-right' : a === 'center' ? 'text-center' : 'text-left';

// Static strings so Tailwind's JIT sees them (never build these dynamically).
const HIDE_BELOW_CLASS: Record<string, string> = {
  sm: 'hidden sm:table-cell',
  md: 'hidden md:table-cell',
  lg: 'hidden lg:table-cell',
  xl: 'hidden xl:table-cell',
};
// Resolve a column's responsive-hide class: explicit hideBelow wins; else the
// legacy hideOnMobile maps to 'md'; else always visible.
const hideClass = (col: { hideBelow?: string; hideOnMobile?: boolean }) =>
  col.hideBelow ? HIDE_BELOW_CLASS[col.hideBelow]
    : col.hideOnMobile ? HIDE_BELOW_CLASS.md
      : undefined;

export function DataTable<T>({
  columns,
  rows,
  rowKey,
  onRowClick,
  loading = false,
  error = null,
  onRetry,
  emptyTitle,
  emptyMessage,
  pagination,
  sort,
  onSort,
  facetOptions,
  facetValues,
  facetLabels,
  headerBodies,
  headerSummaries,
  onFacetChange,
  selectable = false,
  selectedKeys,
  onToggleRow,
  onTogglePage,
  dense = false,
  storageScope,
  className,
}: DataTableProps<T>) {
  // ── Column resize ────────────────────────────────────────────────────────
  // Drag a column's right edge to widen/narrow it. Widths persist per grid
  // layout (keyed by the column-key SET) in localStorage so they survive
  // reloads. Presentational only — never touches data, server sort, or filters.
  // NOTE: declared before the early returns below to respect rules-of-hooks.
  //
  // The keys are SORTED so a layout's identity is its SET of columns, not their
  // arrangement. Joining them in display order meant every drag in the column
  // chooser produced a different key, silently discarding the widths the user
  // had dragged. A set is what this was always meant to key on; reordering only
  // became routine once every column could move.
  const resizeStorageKey = React.useMemo(
    () => `dt-widths:${storageScope ? `${storageScope}:` : ''}${columns.map((c) => c.key).sort().join(',')}`,
    [columns, storageScope],
  );
  const [colWidths, setColWidths] = React.useState<Record<string, number>>(() => {
    try {
      const raw = typeof localStorage !== 'undefined' ? localStorage.getItem(resizeStorageKey) : null;
      return raw ? (JSON.parse(raw) as Record<string, number>) : {};
    } catch { return {}; }
  });
  const dragRef = React.useRef<{ key: string; startX: number; startW: number } | null>(null);
  const widthsRef = React.useRef(colWidths);
  widthsRef.current = colWidths;

  const onResizeMove = React.useCallback((e: PointerEvent) => {
    const d = dragRef.current;
    if (!d) return;
    const w = Math.min(640, Math.max(64, d.startW + (e.clientX - d.startX)));
    setColWidths((prev) => ({ ...prev, [d.key]: w }));
  }, []);
  const onResizeEnd = React.useCallback(() => {
    dragRef.current = null;
    window.removeEventListener('pointermove', onResizeMove);
    window.removeEventListener('pointerup', onResizeEnd);
    document.body.style.userSelect = '';
    try { localStorage.setItem(resizeStorageKey, JSON.stringify(widthsRef.current)); } catch { /* ignore */ }
  }, [onResizeMove, resizeStorageKey]);
  const startResize = React.useCallback((e: React.PointerEvent, key: string) => {
    e.preventDefault();
    e.stopPropagation();
    const th = (e.currentTarget as HTMLElement).closest('th');
    dragRef.current = { key, startX: e.clientX, startW: th ? th.offsetWidth : 120 };
    document.body.style.userSelect = 'none';
    window.addEventListener('pointermove', onResizeMove);
    window.addEventListener('pointerup', onResizeEnd);
  }, [onResizeMove, onResizeEnd]);
  React.useEffect(() => () => {
    window.removeEventListener('pointermove', onResizeMove);
    window.removeEventListener('pointerup', onResizeEnd);
  }, [onResizeMove, onResizeEnd]);

  if (loading) return <LoadingState rows={6} />;
  if (error) return <ErrorState detail={error} onRetry={onRetry} />;

  // Note: an EMPTY result set no longer replaces the whole table — the header
  // (and its per-column filter funnels) stays visible so a filter that matched
  // nothing can be adjusted/cleared from the column it came from. The empty
  // message renders as a single spanning row in the body below.
  const isEmpty = rows.length === 0;
  const bodyColSpan = columns.length + (selectable ? 1 : 0);

  const totalPages = pagination ? Math.max(1, Math.ceil(pagination.total / pagination.pageSize)) : 1;
  const cellPad = dense ? 'px-3 py-2.5' : 'px-3 py-3';
  const sel = selectedKeys ?? new Set<string>();
  const pageKeys = selectable ? rows.map((r, i) => rowKey(r, i)) : [];
  const allPageSelected = selectable && pageKeys.length > 0 && pageKeys.every((k) => sel.has(k));

  return (
    <div className={cn('w-full', className)}>
      <div className="overflow-x-auto">
        <table className="w-full border-collapse text-sm">
          <thead className="sticky top-0 z-10 bg-muted/40 backdrop-blur">
            <tr className="border-b border-border/70">
              {selectable && (
                <th className="w-10 px-3 py-2">
                  <input
                    type="checkbox"
                    aria-label="Select all rows on this page"
                    className="h-4 w-4 cursor-pointer rounded border-input align-middle accent-primary"
                    checked={allPageSelected}
                    onChange={() => onTogglePage?.(pageKeys, allPageSelected)}
                  />
                </th>
              )}
              {columns.map((col) => {
                const sortable = !!(col.sortKey && onSort);
                const active = sortable && sort?.key === col.sortKey;
                // Header funnel: explicit filterKey, else auto-match the column
                // key to a supplied facet. Shown only when that key has options
                // and a change handler exists (server-driven, same as toolbar).
                // A column is filterable if its key maps to EITHER an
                // enumerated option list (the original checklist funnel) or a
                // custom body (text / money / date). Before the second branch
                // existed, a column could only be filtered when its facet
                // carried `options`, which is why every text, money and date
                // column in the product showed sort and nothing else.
                const fKey = col.filterKey
                  ?? (facetOptions?.[col.key] || headerBodies?.[col.key] ? col.key : undefined);
                const fOptions = fKey ? facetOptions?.[fKey] : undefined;
                const fBody = fKey ? headerBodies?.[fKey] : undefined;
                const hasFilter = !!(
                  fKey && onFacetChange && (fBody || (fOptions && fOptions.length > 0))
                );
                return (
                  <th
                    key={col.key}
                    style={(colWidths[col.key] ?? col.maxWidthPx) ? { width: colWidths[col.key] ?? col.maxWidthPx } : undefined}
                    className={cn(
                      'group/th relative whitespace-nowrap px-3 py-2.5 text-xs font-semibold uppercase tracking-wide text-muted-foreground',
                      alignClass(col.align), !colWidths[col.key] && !col.maxWidthPx && col.width, hideClass(col),
                    )}
                  >
                    <span className={cn('inline-flex items-center gap-1', col.align === 'right' && 'flex-row-reverse')}>
                      {sortable ? (
                        <button
                          type="button"
                          onClick={() => onSort!(col.sortKey!)}
                          className={cn(
                            'inline-flex items-center gap-1 uppercase tracking-wide transition-colors hover:text-foreground',
                            col.align === 'right' && 'flex-row-reverse',
                            active && 'text-foreground',
                          )}
                        >
                          {col.header}
                          {active ? (
                            sort!.order === 'asc'
                              ? <ChevronUp className="h-3.5 w-3.5" />
                              : <ChevronDown className="h-3.5 w-3.5" />
                          ) : (
                            <ChevronsUpDown className="h-3.5 w-3.5 opacity-40" />
                          )}
                        </button>
                      ) : (
                        col.header
                      )}
                      {hasFilter && (
                        <HeaderFilter
                          label={(fKey && facetLabels?.[fKey]) || (typeof col.header === 'string' ? col.header : fKey!)}
                          options={fOptions ?? []}
                          value={facetValues?.[fKey!] ?? ''}
                          onChange={(v) => onFacetChange!(fKey!, v)}
                          body={fBody}
                          summary={fKey ? headerSummaries?.[fKey] : undefined}
                        />
                      )}
                    </span>
                    {/* Drag handle — resize this column. stopPropagation keeps
                        it from triggering the header's sort/click. */}
                    <span
                      role="separator"
                      aria-orientation="vertical"
                      title="Drag to resize"
                      onPointerDown={(e) => startResize(e, col.key)}
                      onClick={(e) => e.stopPropagation()}
                      className="absolute right-0 top-0 z-10 h-full w-1.5 cursor-col-resize touch-none select-none bg-transparent transition-colors hover:bg-primary/40 group-hover/th:bg-border"
                    />
                  </th>
                );
              })}
            </tr>
          </thead>
          <tbody>
            {isEmpty && (
              <tr>
                <td colSpan={bodyColSpan} className="p-0">
                  <EmptyState title={emptyTitle} message={emptyMessage} onRetry={onRetry} />
                </td>
              </tr>
            )}
            {rows.map((row, i) => {
              const key = rowKey(row, i);
              const rowSelected = selectable && sel.has(key);
              return (
              <tr
                key={key}
                onClick={onRowClick ? () => onRowClick(row) : undefined}
                className={cn(
                  'border-b border-border/60 transition-colors',
                  onRowClick && 'cursor-pointer hover:bg-muted/40',
                  rowSelected && 'bg-primary/5',
                )}
              >
                {selectable && (
                  <td className="w-10 px-3" onClick={(e) => e.stopPropagation()}>
                    <input
                      type="checkbox"
                      aria-label="Select row"
                      className="h-4 w-4 cursor-pointer rounded border-input align-middle accent-primary"
                      checked={rowSelected}
                      onChange={() => onToggleRow?.(key)}
                    />
                  </td>
                )}
                {columns.map((col) => {
                  const eff = colWidths[col.key] ?? col.maxWidthPx;
                  const content = col.cell(row, i);
                  // Auto-tooltip: when a bounded cell renders plain text, show the
                  // full value on hover (JSX cells set their own title if needed).
                  const cellTitle = typeof content === 'string' || typeof content === 'number'
                    ? String(content)
                    : undefined;
                  return (
                    <td
                      key={col.key}
                      // Bound the cell width so a truncate cell can ellipsize;
                      // the same bound follows a resized column.
                      style={eff ? { maxWidth: eff, width: colWidths[col.key] ?? undefined } : undefined}
                      className={cn(
                        // Single-line cells (matches the header): a short name no
                        // longer collapses to one word per line when the auto table
                        // squeezes its column. Overflow scrolls horizontally.
                        cellPad, 'align-middle whitespace-nowrap', alignClass(col.align),
                        hideClass(col), col.className,
                      )}
                    >
                      {/* A bounded column (maxWidthPx or a resized width) clips its
                          content to that width so long text/badges can't overflow
                          into the neighbouring column. Unbounded cells render as-is. */}
                      {eff ? <div className="truncate" title={cellTitle}>{content}</div> : content}
                    </td>
                  );
                })}
              </tr>
            );
            })}
          </tbody>
        </table>
      </div>

      {pagination && (
        <div className="flex items-center justify-between border-t border-border px-3 py-2 text-xs text-muted-foreground">
          <span className="tabular-nums">
            {pagination.total === 0
              ? '0 results'
              : `${(pagination.page - 1) * pagination.pageSize + 1}–${Math.min(
                  pagination.page * pagination.pageSize,
                  pagination.total,
                )} of ${pagination.total}`}
          </span>
          <div className="flex items-center gap-2">
            <span className="tabular-nums">Page {pagination.page} / {totalPages}</span>
            <Button
              variant="outline" size="sm" className="h-7 w-7 p-0"
              disabled={pagination.page <= 1}
              onClick={() => pagination.onPageChange(pagination.page - 1)}
              aria-label="Previous page"
            >
              <ChevronLeft className="h-4 w-4" />
            </Button>
            <Button
              variant="outline" size="sm" className="h-7 w-7 p-0"
              disabled={pagination.page >= totalPages}
              onClick={() => pagination.onPageChange(pagination.page + 1)}
              aria-label="Next page"
            >
              <ChevronRight className="h-4 w-4" />
            </Button>
          </div>
        </div>
      )}
    </div>
  );
}

export default DataTable;
