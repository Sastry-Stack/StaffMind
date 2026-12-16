/**
 * EntityGrid — the ONE reusable listing shell (search · sort · paginate ·
 * export), wrapping the shared DataTable. Every entity list (Opportunities,
 * Accounts, Contacts, Leads, Activities, Quotes) is a thin config of this:
 * pass a fetcher + columns and you get a clean, consistent, D365-style grid.
 *
 * Server-driven: keyword (debounced), column sort (asc/desc) and pagination
 * all round-trip to the backend — no client-side row caps.
 */
import { useEffect, useState, type ReactNode, type CSSProperties } from 'react';
import { Search, Columns3, ListFilter, RefreshCw, Minus, Plus, Maximize2, Minimize2, AlertTriangle, GripVertical, FilterX, type LucideIcon } from 'lucide-react';
import {
  DropdownMenu, DropdownMenuTrigger, DropdownMenuContent, DropdownMenuCheckboxItem, DropdownMenuLabel, DropdownMenuSeparator,
} from '@/components/ui/dropdown-menu';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import { DataTable, type Column, type SortState } from './DataTable';
import {
  DateRangeFilter, EMPTY_RANGE, rangeForPreset, type DateRangeValue,
} from './DateRangeFilter';
import { instantRangeToUtc, getUserTimeZone } from '@/lib/format';
import { FacetFilter, type FacetConfig } from './FacetFilter';
import { POPOVER_FIT, popoverMaxHeight } from './popoverFit';
import { ExportMenu } from '@/components/shared/ExportMenu';
import { SavedViewPicker } from '@/components/shared/SavedViewPicker';
import type { SavedViewPayload, SavedViewRecord } from '@/lib/api/endpoints';
import type { ExportDataset, ExportFormat } from '@/lib/api/endpoints';
import { useRemoteData } from '@/lib/api/useRemoteData';
import { RemoteBoundary } from '@/lib/api/RemoteBoundary';
import { useAuth } from '@/contexts/AuthContext';
import {
  gridPrefKey,
  readGridPref,
  parseStringList,
  initialHiddenColumns,
  defaultHiddenColumns,
  orderedColumnKeys,
  gridViewKey,
  parseGridView,
  gridViewIsMeaningful,
} from './gridPrefs';

export interface EntityGridPage<T> {
  rows: T[];
  total: number;
}

/** Everything the grid is currently filtered/sorted by. Handed to `fetchPage`
 *  (plus paging) and to `exportParams` (without) so a page maps its filters to
 *  API params in ONE place and the export can never diverge from the list. */
export interface GridFilterState {
  q: string;
  sort: string;
  order: 'asc' | 'desc';
  dateFrom: string | null;
  dateTo: string | null;
  /** Selected value per facet key ('' / absent = no filter on that facet). */
  facets: Record<string, string>;
  /** True while the optional `attention` quick-filter chip is toggled on.
   *  The page decides what this means (e.g. return only the rows that need
   *  the owner now). Undefined/absent for grids with no attention chip. */
  attentionActive?: boolean;
}

export interface EntityGridProps<T> {
  /** Stable base for the query cache key (e.g. ['accounts','grid']). */
  queryKey: readonly unknown[];
  /** Server fetch for one page. */
  fetchPage: (p: GridFilterState & {
    page: number;
    pageSize: number;
  }) => Promise<EntityGridPage<T>>;
  columns: Column<T>[];
  rowKey: (row: T) => string;
  onRowClick?: (row: T) => void;
  defaultSort: SortState;
  pageSize?: number;
  searchPlaceholder?: string;
  /** False for a list whose route takes no keyword (the search box would be a
   *  control that does nothing). Defaults to true. */
  searchable?: boolean;
  /** When set, shows the date-range quick-filter (server filters this date). */
  dateRangeLabel?: string;
  /** Classifies the filtered date column (User Timezone Capability). 'instant'
   *  (default — created_at/updated_at): the user's LOCAL day range is converted
   *  to UTC instant bounds in their zone. 'calendar' (close/due/validity date):
   *  sent as the raw yyyy-mm-dd, never tz-converted — a day is not a moment. */
  dateRangeField?: 'instant' | 'calendar';
  /** Which COLUMN gets the date funnel in its header. Defaults to 'created',
   *  the column both grids put their created-at range on. Set it when the
   *  range filters a differently-named column. */
  dateRangeColumnKey?: string;
  /** Categorical quick-filters (status/stage/…) rendered as toolbar selects. */
  facets?: FacetConfig[];
  /** Externally-driven facet values (key → value) merged ON TOP of the grid's
   *  own facet selections — lets an above-grid panel (e.g. Lead Analytics)
   *  filter the grid from a chart/KPI click. Optional; grids that don't pass
   *  it behave exactly as before. */
  externalFacets?: Record<string, string>;
  /** Turn on personal saved views for this grid, keyed by the server's grid name
   *  ('opportunities' | 'leads' | 'accounts' | 'contacts').
   *
   *  OMIT IT and the grid behaves exactly as before: no picker renders, no
   *  request is made, and none of the state below is touched. That is deliberate
   *  — it is what makes "nothing breaks on the grids that do not opt in" a
   *  property of the code rather than a promise. */
  savedViewsEntity?: string;
  /** Plural noun for the picker's "All …" entry. Defaults to `entity`. */
  savedViewsNoun?: string;
  /** True while the URL carries a drill-through (?account_id, ?close_date_from,
   *  …). Suppresses auto-applying the user's DEFAULT view, so a link from Today
   *  or a dashboard always lands on the rows it promised. The page knows this;
   *  the grid cannot work it out for itself. */
  deepLinked?: boolean;
  emptyTitle?: string;
  emptyMessage?: string;
  /** Server-side export (optional — omit both and no Export button renders).
   *
   *  `exportDataset` names the backend route (`/api/v1/exports/{dataset}.{fmt}`)
   *  and `exportParams` maps the grid's live filter state onto that route's
   *  query params. Give `exportParams` the SAME mapping function `fetchPage`
   *  uses — that is the whole contract: one mapping, so the downloaded file and
   *  the on-screen list are filtered identically. The visible columns are added
   *  automatically from each column's `exportField`. */
  exportDataset?: ExportDataset;
  exportParams?: (f: GridFilterState) => Record<string, unknown>;
  /** Formats offered in the Export menu. Defaults to CSV + Excel. */
  exportFormats?: ExportFormat[];
  /** Icon for the Export button (see ExportMenu `icon`). Defaults to download. */
  exportIcon?: LucideIcon;
  /** Return a reason string when the CURRENT view cannot be exported faithfully
   *  — e.g. Leads' "Needs you now" chip filters client-side, so the server has
   *  no way to reproduce it. The button then renders disabled with that reason
   *  as its tooltip. Shipping a file that quietly differs from the screen would
   *  be worse than not shipping one; say so instead. */
  exportDisabledReason?: (f: GridFilterState) => string | null;
  /** Row selection + bulk actions. When `selectable`, a checkbox column
   *  appears and `bulkActions` renders above the table while ≥1 row is
   *  selected. Selection is by rowKey (stable across server pages). */
  selectable?: boolean;
  bulkActions?: (ctx: { keys: string[]; clear: () => void; refetch: () => void }) => ReactNode;
  /** Optional attention quick-filter chip (e.g. "Needs you now"). When the
   *  page provides it an amber toggle appears in the toolbar; toggling flows
   *  `attentionActive` into fetchPage so the page returns the filtered set.
   *  `count` renders as a badge (page-computed; null hides it). */
  attention?: { label: string; title?: string; count: number | null };
  /** Optional page-specific toolbar buttons (e.g. "Lead analytics"), rendered
   *  next to the search box. Kept generic so only the pages that need it opt in. */
  toolbarActions?: ReactNode;
  /** Per-row action menu (open/edit/deactivate/delete). Rendered in a trailing
   *  column; `refetch` reloads the current page after a lifecycle mutation. */
  rowActions?: (row: T, ctx: { refetch: () => void }) => ReactNode;
  /** Plural noun for the toolbar count chip ("7 leads"). Defaults to
   *  queryKey[0]; set it when the cache key is not a word a person should
   *  read (e.g. the Staffing grids, whose keys keep their prefs apart). */
  countLabel?: string;
}

export function EntityGrid<T>({
  queryKey,
  fetchPage,
  columns,
  rowKey,
  onRowClick,
  defaultSort,
  pageSize = 25,
  searchPlaceholder = 'Filter by keyword…',
  searchable = true,
  dateRangeLabel,
  dateRangeField = 'instant',
  dateRangeColumnKey,
  facets,
  emptyTitle,
  emptyMessage,
  exportDataset,
  exportParams,
  exportFormats,
  exportIcon,
  exportDisabledReason,
  selectable = false,
  bulkActions,
  rowActions,
  attention,
  toolbarActions,
  externalFacets,
  savedViewsEntity,
  savedViewsNoun,
  deepLinked = false,
  countLabel,
}: EntityGridProps<T>) {
  // All per-grid view prefs (columns / order / zoom / filters) are keyed PER
  // USER so two accounts on one browser never share a layout. `entity` is the
  // grid's stable name (queryKey[0]); `userId` scopes it. Reads fall back to
  // the pre-scoping (legacy) key so a returning user keeps their setup.
  const { user } = useAuth();
  const userId = user?.id ?? null;
  const entity = String(queryKey[0] ?? 'grid');

  // RESTORE the filter selection for this tab.
  //
  // Opening a record and coming back used to land on an unfiltered list: the
  // page-level URL params survived (Phase 2 `returnTo`), but the grid's OWN
  // keyword, sort, date range, facets and page number lived in plain state
  // and died with the unmount. From the user's side there is no difference
  // between the two tiers — they filtered to twelve deals, opened one, came
  // back to sixty-seven.
  //
  // Skipped entirely for a deep link: a drill from a KPI tile promises a
  // specific set of rows, and silently re-applying last time's filter on top
  // would show something nobody asked for. Same reason `deepLinked` already
  // suppresses the user's default saved view.
  const restored = (() => {
    if (deepLinked) return null;
    try {
      const v = parseGridView(sessionStorage.getItem(gridViewKey(entity, userId)));
      return gridViewIsMeaningful(v) ? v : null;
    } catch { return null; }   // private mode / blocked storage
  })();

  const [q, setQ] = useState(() => restored?.q ?? '');
  // Seeded too, so the first fetch after a restore already carries the
  // keyword instead of firing once unfiltered and again a debounce later.
  const [debouncedQ, setDebouncedQ] = useState(() => restored?.q ?? '');

  const [sort, setSort] = useState<SortState>(
    () => (restored?.sortKey
      ? { key: restored.sortKey, order: restored.sortOrder }
      : defaultSort),
  );
  const [range, setRange] = useState<DateRangeValue>(
    () => (restored
      ? { preset: restored.rangePreset, from: restored.rangeFrom, to: restored.rangeTo }
      : EMPTY_RANGE),
  );
  const [facetValues, setFacetValues] = useState<Record<string, string>>(
    () => restored?.facets ?? {},
  );
  const [page, setPage] = useState(() => restored?.page ?? 1);
  // Bumped after a row/bulk lifecycle mutation to force a page refetch.
  const [reloadNonce, setReloadNonce] = useState(0);
  const refetch = () => setReloadNonce((n) => n + 1);


  // Row-density zoom (− / % / +) — persisted per grid like the column chooser.
  // Applied as CSS `zoom` on the table card so rows scale without breaking the
  // table's own width/scroll. Clamped 70–130%.
  const zoomStorageKey = gridPrefKey('zoom', entity, userId);
  const [zoom, setZoom] = useState<number>(() => {
    try {
      const n = Number(readGridPref(localStorage, 'zoom', entity, userId));
      return Number.isFinite(n) && n >= 70 && n <= 130 ? n : 100;
    } catch { return 100; }
  });
  const bumpZoom = (delta: number) =>
    setZoom((z) => {
      const next = Math.min(130, Math.max(70, z + delta));
      try { localStorage.setItem(zoomStorageKey, String(next)); } catch { /* private mode */ }
      return next;
    });
  // Attention quick-filter (e.g. "Needs you now") — toggled on/off; the flag
  // flows into fetchPage so the page returns the filtered set.
  const [attentionActive, setAttentionActive] = useState(false);
  // Fullscreen — the grid takes over the viewport (Esc or the toggle exits).
  const [fullscreen, setFullscreen] = useState(false);
  // Brief spin on the Refresh button (no isFetching on the 4-state hook).
  const [spinning, setSpinning] = useState(false);

  // Column chooser — per-user show/hide, persisted per grid (localStorage).
  // The first column is the row's identity anchor and can never be hidden.
  // First visit (no stored choice) seeds from each column's `defaultHidden`
  // flag → the grid opens on its curated 5–6 most-useful fields; a stored
  // choice always wins, so existing users are never overridden.
  const colStorageKey = gridPrefKey('columns', entity, userId);
  const persistHidden = (next: Set<string>) => {
    try { localStorage.setItem(colStorageKey, JSON.stringify([...next])); } catch { /* private mode */ }
  };
  const [hiddenCols, setHiddenCols] = useState<Set<string>>(() =>
    initialHiddenColumns(columns, parseStringList(readGridPref(localStorage, 'columns', entity, userId))),
  );
  const toggleColumn = (key: string) =>
    setHiddenCols((prev) => {
      const next = new Set(prev);
      next.has(key) ? next.delete(key) : next.add(key);
      persistHidden(next);
      return next;
    });
  const columnLabel = (c: Column<T>) =>
    typeof c.header === 'string' && c.header.trim()
      ? c.header
      : c.key.replace(/_/g, ' ').replace(/\b\w/g, (ch) => ch.toUpperCase());

  // Column ORDER — per-user drag-to-reorder, persisted per grid (localStorage),
  // alongside show/hide above. EVERY column reorders, the identity anchor (the
  // clickable name) included — UAT asked to be able to put Account ahead of
  // Opportunity. The anchor keeps exactly ONE privilege: it can never be HIDDEN
  // (see `visibleColumns`), so row-click identity never breaks wherever the user
  // drags it. Movable and mandatory are separate properties, and only the second
  // one still applies here.
  const anchorKey = columns[0]?.key;
  const orderStorageKey = gridPrefKey('colorder', entity, userId);
  const [colOrder, setColOrder] = useState<string[]>(
    () => parseStringList(readGridPref(localStorage, 'colorder', entity, userId)) ?? [],
  );
  // Arranging the keys — including restoring the anchor to the front of an
  // order saved before it was movable — is pure, so it lives in `gridPrefs`
  // beside the other pref helpers and is unit-tested there rather than through
  // this component.
  const orderedKeys = orderedColumnKeys(columns.map((c) => c.key), colOrder);
  const orderedColumns: Column<T>[] = orderedKeys
    .map((k) => columns.find((c) => c.key === k))
    .filter((c): c is Column<T> => !!c);
  const reorderColumn = (fromKey: string, toKey: string) => {
    const current = orderedColumns.map((c) => c.key);
    const from = current.indexOf(fromKey);
    const to = current.indexOf(toKey);
    if (from < 0 || to < 0 || from === to) return;
    const next = [...current];
    const [moved] = next.splice(from, 1);
    next.splice(to, 0, moved);
    try { localStorage.setItem(orderStorageKey, JSON.stringify(next)); } catch { /* private mode */ }
    setColOrder(next);
  };
  // "Reset to defaults" — restore this grid's curated default-visible set and
  // drop any custom column order, so a user who over-customized has a one-click
  // way home. Shown only when the layout differs from the default.
  const defaultHidden = defaultHiddenColumns(columns);
  const columnsCustomized =
    colOrder.length > 0 ||
    hiddenCols.size !== defaultHidden.size ||
    [...hiddenCols].some((k) => !defaultHidden.has(k));
  const resetColumns = () => {
    setHiddenCols(defaultHidden);
    persistHidden(defaultHidden);
    setColOrder([]);
    try { localStorage.removeItem(orderStorageKey); } catch { /* private mode */ }
  };
  // The key currently being dragged in the column manager (drop-target styling).
  const [dragKey, setDragKey] = useState<string | null>(null);

  const visibleColumns = orderedColumns.filter((c) => c.key === anchorKey || !hiddenCols.has(c.key));

  // Stable primitive of the facet selection for the query key + a clean object
  // to hand to fetchPage (only the non-empty selections).
  const externalKey = externalFacets
    ? Object.entries(externalFacets).filter(([, v]) => v).map(([k, v]) => `${k}:${v}`).sort().join('|')
    : '';
  const facetKey = `${(facets ?? []).map((f) => `${f.key}:${facetValues[f.key] ?? ''}`).join('|')}||ext:${externalKey}`;
  const activeFacets: Record<string, string> = {};
  for (const f of facets ?? []) {
    const v = facetValues[f.key];
    if (v) activeFacets[f.key] = v;
  }
  // External (panel-driven) facets win over the grid's own selections.
  if (externalFacets) {
    for (const [k, v] of Object.entries(externalFacets)) {
      if (v) activeFacets[k] = v;
    }
  }
  const setFacet = (key: string, v: string) => {
    setFacetValues((prev) => ({ ...prev, [key]: v }));
    setPage(1);
  };

  // "Clear filters" — one reset for every active filter this grid owns
  // (keyword + date range + all facet selections). Shown only when at least
  // one is set. External (panel-driven) facets are the parent's to clear.
  const anyFilterActive =
    !!debouncedQ || !!q || !!range.from || !!range.to ||
    Object.values(facetValues).some(Boolean);
  // PERSIST the selection for this tab, so a trip to a record and back lands
  // on the same rows. Written on every change rather than on unmount: an
  // unmount handler misses a hard navigation and a reload, which are two of
  // the three ways people leave a grid.
  //
  // Deep links are never written — the stored view would then carry whatever
  // a KPI tile had drilled to and re-apply it on a later ordinary visit.
  useEffect(() => {
    if (deepLinked) return;
    try {
      sessionStorage.setItem(gridViewKey(entity, userId), JSON.stringify({
        q: debouncedQ,
        sortKey: sort.key,
        sortOrder: sort.order,
        rangePreset: range.preset,
        rangeFrom: range.from,
        rangeTo: range.to,
        facets: facetValues,
        page,
      }));
    } catch { /* private mode / blocked storage — filters just stop persisting */ }
  }, [deepLinked, entity, userId, debouncedQ, sort.key, sort.order,
      range.preset, range.from, range.to, facetValues, page]);

  const clearAllFilters = () => {
    setQ('');
    setDebouncedQ('');
    setRange(EMPTY_RANGE);
    setFacetValues({});
    setPage(1);
    // Forget the stored view as well. Without this the state above is reset
    // and then restored from storage on the next mount — "Clear filters"
    // would appear to work and silently undo itself.
    try { sessionStorage.removeItem(gridViewKey(entity, userId)); } catch { /* blocked */ }
  };

  /** The applied saved view, when it belongs to somebody else. Drives the
   *  empty state only — see `effectiveEmptyMessage`. */
  const [activeSavedView, setActiveSavedView] =
    useState<SavedViewRecord | null>(null);

  /** What an empty table SAYS when the applied view belongs to somebody else.
   *
   *  A shared view carries filters, not rows, so the recipient's list still
   *  runs under their own access — and a view built by someone who can see
   *  more than they can legitimately returns nothing. A blank table reads as a
   *  bug, and the honest line is the difference between "the product is
   *  broken" and "this isn't mine to see".
   *
   *  It says MAY, not DOES: we cannot tell "empty because your access excludes
   *  it" from "empty because nothing matches today", and claiming the first
   *  would be a guess dressed as an explanation.
   */
  const effectiveEmptyMessage =
    activeSavedView && activeSavedView.is_mine === false
      ? `No ${savedViewsNoun ?? entity} match this view. It was shared by `
        + `${activeSavedView.owner_name ?? 'a colleague'} and may filter on `
        + `data you do not have access to.`
      : emptyMessage;

  // ── Saved views ────────────────────────────────────────────────────────────
  // A view is read from, and written into, the SAME state the toolbar controls
  // drive — so a saved view can never diverge from what the filters show, and
  // `fetchPage`/`exportParams` need no knowledge of views at all.
  const currentViewPayload = (): SavedViewPayload => ({
    q,
    sort: sort.key,
    order: sort.order,
    // The PRESET, not just the resolved dates — see below for why.
    date_preset: range.preset,
    date_from: range.from,
    date_to: range.to,
    // A view saves what the FILTERS can express — the grid's own selections
    // PLUS any external (drill) facet that maps to a declared facet of this
    // grid. Owner and Region are declared, so a reader who landed here from
    // the Forecast roll-up ("one person's open deals") can keep that list as
    // a view; before this it saved silently WITHOUT the owner and reopened on
    // everybody's deals. Drill-only params (close_date_from, open_only, …)
    // are deliberately left out: no control in `Filters` can show or clear
    // them, and a date window baked in as literals would reopen stale.
    facets: Object.fromEntries(
      Object.entries(activeFacets).filter(
        ([k]) => (facets ?? []).some((f) => f.key === k),
      ),
    ),
    attention_active: attentionActive,
    hidden_columns: [...hiddenCols],
    column_order: [...colOrder],
  });

  const applyViewPayload = (v: SavedViewPayload) => {
    setQ(v.q ?? '');
    // Both, or the grid would show the new keyword while querying the old one
    // until the debounce catches up.
    setDebouncedQ(v.q ?? '');
    if (v.sort) setSort({ key: v.sort, order: v.order === 'asc' ? 'asc' : 'desc' });

    // A rolling window must stay rolling: re-resolve the preset against TODAY
    // rather than restoring the dates it meant when it was saved. Only a
    // 'custom' range keeps its literal dates.
    const preset = v.date_preset || 'any';
    if (preset === 'any') {
      setRange(EMPTY_RANGE);
    } else if (preset === 'custom') {
      setRange({ preset: 'custom', from: v.date_from ?? null, to: v.date_to ?? null });
    } else {
      const r = rangeForPreset(preset);
      setRange({ preset, from: r.from, to: r.to });
    }

    setFacetValues({ ...(v.facets ?? {}) });
    setAttentionActive(Boolean(v.attention_active));

    // Column keys the grid no longer has are DROPPED, not restored. A view saved
    // before a column was renamed or removed must degrade to a working layout —
    // restoring a stale key could hide a column that no longer exists (harmless)
    // or, in the order list, silently drop a real one.
    const known = new Set(columns.map((c) => c.key));
    const hidden = new Set((v.hidden_columns ?? []).filter((k) => known.has(k)));
    setHiddenCols(hidden);
    persistHidden(hidden);
    const order = (v.column_order ?? []).filter((k) => known.has(k));
    setColOrder(order);
    try { localStorage.setItem(orderStorageKey, JSON.stringify(order)); } catch { /* private mode */ }

    setPage(1);
  };

  // "All <noun>" — the grid's own defaults, not an empty view. Reuses the same
  // reset the Clear-filters and Reset-columns affordances already use, so there
  // is one definition of "unfiltered" rather than a third.
  const clearToDefaults = () => {
    clearAllFilters();
    setAttentionActive(false);
    resetColumns();
  };

  // Header funnels reuse the SAME facets as the toolbar Filters (one brain):
  // build an options/label map for every facet that has plain options (custom
  // render facets — e.g. a searchable Account picker — are skipped; they need
  // their own control, not a value list). A column with a matching key (or an
  // explicit filterKey) then shows a funnel driving setFacet.
  const facetOptionsMap: Record<string, { value: string; label: string }[]> = {};
  const facetLabelMap: Record<string, string> = {};
  const headerBodyMap: Record<string, (v: string, on: (x: string) => void) => React.ReactNode> = {};
  const headerSummaryMap: Record<string, (v: string) => string> = {};
  for (const f of facets ?? []) {
    // A facet that brings its own funnel body wins, whatever its other
    // fields say. This is the branch that lets TEXT, MONEY and DATE columns
    // have a header filter: the condition below can only ever admit a facet
    // with an enumerated `options` list, so before this existed those columns
    // were sort-only by construction, not by configuration.
    if (f.headerBody) {
      headerBodyMap[f.key] = f.headerBody;
      facetLabelMap[f.key] = f.label;
      if (f.summarize) headerSummaryMap[f.key] = f.summarize;
      continue;
    }
    // Header funnels are multi-select; a single-select (boolean) facet
    // (multi === false) stays toolbar-only and gets no header funnel.
    if (!f.render && f.multi !== false && f.options && f.options.length > 0) {
      facetOptionsMap[f.key] = f.options;
      facetLabelMap[f.key] = f.label;
    }
  }

  // The DATE column's funnel. Unlike every other filter this one does not ride
  // a facet key — the grid's date range is its own top-level state (`range`,
  // feeding dateFrom/dateTo), so the funnel drives `setRange` directly and the
  // `onChange` the funnel hands it goes unused.
  //
  // `DateRangeFilter` is mounted whole rather than split like AmountFacet was,
  // because it never had a popover of its own: it is an inline select plus two
  // date inputs, which is exactly what a funnel body needs.
  //
  // It is the SAME control and the SAME state as the toolbar's, deliberately:
  // two entry points to one filter, not two filters. Change it in the header
  // and the toolbar updates, and vice versa.
  const dateColumnKey = dateRangeColumnKey ?? 'created';
  if (dateRangeLabel) {
    facetLabelMap[dateColumnKey] = dateRangeLabel;
    headerBodyMap[dateColumnKey] = () => (
      <div className="w-full [&_select]:w-full [&>div]:flex-col [&>div]:items-stretch [&>div]:gap-2">
        <DateRangeFilter label={dateRangeLabel} value={range} onChange={(v) => { setRange(v); setPage(1); }} />
      </div>
    );
    headerSummaryMap[dateColumnKey] = () =>
      (range.from || range.to) ? `${range.from ?? '…'} → ${range.to ?? '…'}` : 'set';
  }

  // Filters picker — which of the configured facets show as an active
  // dropdown, persisted per-grid (localStorage) exactly like the column
  // chooser. Defaults to just the FIRST configured facet (preserves the
  // grid's pre-existing single-facet look) — everything else is available
  // on demand via the "Filters" button instead of cluttering the toolbar.
  const filterStorageKey = gridPrefKey('filters', entity, userId);
  const [visibleFacetKeys, setVisibleFacetKeys] = useState<Set<string>>(() => {
    const stored = parseStringList(readGridPref(localStorage, 'filters', entity, userId));
    if (stored) return new Set(stored);
    return new Set((facets ?? []).slice(0, 1).map((f) => f.key));
  });
  const toggleFacetVisible = (key: string) =>
    setVisibleFacetKeys((prev) => {
      const next = new Set(prev);
      const hiding = next.has(key);
      hiding ? next.delete(key) : next.add(key);
      try { localStorage.setItem(filterStorageKey, JSON.stringify([...next])); } catch { /* private mode */ }
      // Hiding a filter clears its value too — a hidden filter must never
      // keep silently filtering data the user can no longer see or adjust.
      if (hiding) setFacetValues((prevVals) => { const c = { ...prevVals }; delete c[key]; return c; });
      return next;
    });
  const visibleFacets = (facets ?? []).filter((f) => visibleFacetKeys.has(f.key));
  const [selected, setSelected] = useState<Set<string>>(new Set());

  const clearSelection = () => setSelected(new Set());
  const toggleRow = (key: string) =>
    setSelected((prev) => {
      const next = new Set(prev);
      next.has(key) ? next.delete(key) : next.add(key);
      return next;
    });
  const togglePage = (keys: string[], allSelected: boolean) =>
    setSelected((prev) => {
      const next = new Set(prev);
      if (allSelected) keys.forEach((k) => next.delete(k));
      else keys.forEach((k) => next.add(k));
      return next;
    });

  useEffect(() => {
    const t = setTimeout(() => { setDebouncedQ(q); setPage(1); }, 300);
    return () => clearTimeout(t);
  }, [q]);

  // Timezone classification: an INSTANT-column filter (created_at) converts the
  // user's LOCAL day range to UTC instant bounds in their zone; a CALENDAR-date
  // column (close/due date) is sent as-is. The queryKey keeps the local strings
  // for cache identity (they map 1:1 to the sent bounds).
  const apiRange = dateRangeField === 'calendar'
    ? { from: range.from, to: range.to }
    : instantRangeToUtc(range.from, range.to);
  // For an INSTANT range the sent UTC bounds depend on the display zone, so the
  // zone is part of cache identity (a calendar range is zone-independent).
  const tzKey = dateRangeField === 'calendar' ? 'cal' : getUserTimeZone();

  // The one description of "what this grid is currently showing". Both the
  // page fetch and the export are derived from it, so they cannot disagree.
  const exportFilterState: GridFilterState = {
    q: debouncedQ, sort: sort.key, order: sort.order,
    dateFrom: apiRange.from, dateTo: apiRange.to,
    facets: activeFacets, attentionActive,
  };

  const state = useRemoteData<EntityGridPage<T>>(
    [...queryKey, debouncedQ, sort.key, sort.order, range.from, range.to, tzKey, facetKey, page, reloadNonce, attentionActive],
    () => fetchPage({ ...exportFilterState, page, pageSize }),
  );

  // Re-sorting returns to page 1, like every other control on this toolbar
  // (facets, search, the date range, the attention chip, column reorder). Sort
  // was the one that didn't, and the result was specific rather than cosmetic:
  // sorting A-Z from page 3 left you on page 3 of the newly sorted list, so the
  // rows you asked to see were the ones you couldn't. The sort looked broken.
  const onSort = (key: string) => {
    setSort((s) => (s.key === key ? { key, order: s.order === 'asc' ? 'desc' : 'asc' } : { key, order: 'asc' }));
    setPage(1);
  };

  // Live row total for the toolbar count chip (present once the page resolves).
  // queryKey[0] is already the plural entity noun ('leads', 'accounts', …).
  const total = state.status === 'ok' || state.status === 'partial' ? state.data.total : null;
  const countNoun = countLabel ?? String(queryKey[0] ?? 'records');
  const doRefresh = () => {
    state.retry();
    setSpinning(true);
    window.setTimeout(() => setSpinning(false), 700);
  };
  // Esc exits fullscreen so the takeover is never a trap.
  useEffect(() => {
    if (!fullscreen) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') setFullscreen(false); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [fullscreen]);

  // Append a trailing, non-sortable actions column when rowActions is set.
  // Built over the chooser's visible set — actions are never hideable.
  //
  // The header is LABELLED. It used to be blank, following the D365 convention
  // of an unlabelled row-command column, and the result was that an org_admin
  // could not find Delete at all: the only affordance was a muted `⋯` at the far
  // right edge (x=1535 of a 1600px viewport) under an empty heading. One word
  // makes every per-row action on every grid discoverable.
  const gridColumns: Column<T>[] = rowActions
    ? [...visibleColumns, {
        key: '__actions', header: 'Actions', align: 'right',
        cell: (row: T) => rowActions(row, { refetch }),
      }]
    : visibleColumns;

  // Export — the SERVER renders the file (see ExportMenu for why). All this
  // does is describe the current view: the same filter state `fetchPage` gets,
  // mapped by the page's own `exportParams`, plus the columns on screen.
  //
  // This replaced a browser-side CSV builder that swept every server page 200
  // rows at a time. That produced CSV only, wrote no audit row, hand-rolled its
  // quote escaping, ignored the Columns chooser (it used a separate,
  // hand-maintained header/row pair that drifted from the grid), and cost one
  // HTTP round-trip per 200 rows.
  const exportFields = visibleColumns.flatMap((c) =>
    c.exportField ? (Array.isArray(c.exportField) ? c.exportField : [c.exportField]) : [],
  );

  const exportQuery = exportParams
    ? {
        ...exportParams(exportFilterState),
        // Absent when no column opts in, so the server falls back to the
        // dataset's full catalogue rather than emitting a headerless file.
        columns: exportFields.length ? exportFields.join(',') : undefined,
      }
    : null;
  const exportBlockedBecause = exportDisabledReason?.(exportFilterState) ?? null;

  return (
    // min-w-0: when the grid sits inside a flex row (e.g. the Opportunities
    // List/Board wrapper), a flex item defaults to min-width:auto and grows to
    // its content — the wide table then overflowed the page with NO scrollbar
    // instead of scrolling inside its own overflow-x-auto. min-w-0 lets the
    // item shrink to the row width so the table scroller actually scrolls.
    // (No-op for block parents, so safe on every entity list.)
    <div className={fullscreen
      ? 'fixed inset-0 z-50 space-y-3 overflow-auto bg-background p-4'
      : 'min-w-0 space-y-3'}>
      {/* flex-wrap: with several facet dropdowns enabled (Opportunities has 3,
          Leads 4) the toolbar overran the row and pushed controls off-screen;
          wrapping keeps them on the page. */}
      {/* ROW 1 — FIXED chrome. Same controls, same order, same geometry on
          every grid and at every filter count.
          `xl:flex-nowrap` is the load-bearing bit. While this row wrapped,
          the `ml-auto` cluster at its end dropped to a line of its own the
          moment the row was a few pixels short — a gap after Export and a
          near-empty band under it. Below xl it still wraps, because there
          genuinely is not room for one line. */}
      <div className="flex flex-wrap items-center gap-2.5 xl:flex-nowrap">
        {/* Leftmost: "what am I looking at". Renders only for a grid that opted
            in, so the other grids' toolbars are byte-identical to before. */}
        {savedViewsEntity && (
          <div className="shrink-0">
          <SavedViewPicker
            entity={savedViewsEntity}
            noun={savedViewsNoun ?? entity}
            deepLinked={deepLinked}
            currentPayload={currentViewPayload}
            onApply={applyViewPayload}
            onClear={clearToDefaults}
            onActiveChange={setActiveSavedView}
          />
          </div>
        )}
        {/* FIXED width, not `flex-1 max-w-sm`.
            As a flex item it gave up space to every control beside it, so each
            filter added to the toolbar shrank the search box — on Opportunities
            it had been squeezed to "Filter by ke…". The row's job is stable
            chrome; the things that vary live on the row below. */}
        {searchable && (
        <div className="relative w-full shrink-0 sm:w-[20rem] xl:w-auto xl:min-w-[13rem] xl:max-w-[20rem] xl:flex-1 xl:shrink">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
          <input
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder={searchPlaceholder}
            className="h-9 w-full rounded-lg border border-input bg-background pl-9 pr-3 text-sm outline-none focus:ring-2 focus:ring-ring"
          />
        </div>
        )}
        {/* Filters picker — same shape as the Columns chooser below: pick
            which of the available fields show as an active filter dropdown,
            instead of cluttering the toolbar with every configured facet. */}
        {(facets ?? []).length > 0 && (
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <button
                aria-label="Choose filters"
                title="Choose filters"
                className="inline-flex shrink-0 items-center gap-1.5 rounded-lg border border-border px-3 py-2 text-sm font-medium hover:bg-accent"
              >
                <ListFilter className="h-4 w-4" /> Filters
              </button>
            </DropdownMenuTrigger>
            {/* Same placement fix the Columns popover below already carries,
                and for the same reason — it just never got it. With no `side`
                or `collisionPadding` and no viewport-relative height, Radix
                flips the menu upward when the toolbar sits low on the page and
                the list runs off the TOP of the screen, leaving the first
                rows unreachable.
                It started overflowing once per-column text and date filters
                were added: the list grew past the space above the toolbar.
                Binding the height to the space actually available makes it
                scroll internally instead of growing without limit. */}
            <DropdownMenuContent
              align="end"
              {...POPOVER_FIT}
              className="max-w-[16rem] overflow-y-auto"
              // A DropdownMenu, not a Popover, so it measures into its own
              // CSS variable — the only reason this does not use
              // `popoverMaxHeight()` like every other menu here.
              style={{ maxHeight: 'min(24rem, var(--radix-dropdown-menu-content-available-height, 24rem))' }}
            >
              <DropdownMenuLabel className="text-xs">Show filters</DropdownMenuLabel>
              <DropdownMenuSeparator />
              {(facets ?? []).map((f) => (
                <DropdownMenuCheckboxItem
                  key={f.key}
                  checked={visibleFacetKeys.has(f.key)}
                  onCheckedChange={() => toggleFacetVisible(f.key)}
                  onSelect={(e) => e.preventDefault()}
                >
                  {f.label}
                </DropdownMenuCheckboxItem>
              ))}
            </DropdownMenuContent>
          </DropdownMenu>
        )}
        {/* Column manager — the AntD/D365 "column settings" affordance:
            check/uncheck to show/hide AND drag the handle to reorder. Persisted
            per-grid. The identity anchor (first column) is pinned + always on. */}
        <Popover>
          <PopoverTrigger asChild>
            <button
              aria-label="Choose columns"
              title="Choose columns"
              className="inline-flex shrink-0 items-center gap-1.5 rounded-lg border border-border px-3 py-2 text-sm font-medium hover:bg-accent"
            >
              <Columns3 className="h-4 w-4" /> Columns
            </button>
          </PopoverTrigger>
          {/* Placement pinned, not defaulted. With no `side`/`collisionPadding`
              and no viewport-relative height, a toolbar sitting low on the page
              made Radix flip this upward and the list ran off the TOP of the
              screen — the first rows were unreachable. Same fix as the shared
              DateField: open below, keep a margin, and bind the height to the
              space actually available so it scrolls internally instead. */}
          <PopoverContent
            align="end"
            {...POPOVER_FIT}
            className="flex w-56 flex-col overflow-hidden p-2"
            style={popoverMaxHeight()}
          >
            <div className="flex items-center justify-between px-1 pb-1.5">
              <p className="text-xs font-medium text-muted-foreground">Columns · drag to reorder</p>
              {columnsCustomized && (
                <button
                  type="button"
                  onClick={resetColumns}
                  className="text-xs font-medium text-primary hover:underline"
                  title="Restore the default columns for this grid"
                >
                  Reset
                </button>
              )}
            </div>
            <div className="min-h-0 flex-1 space-y-0.5 overflow-y-auto">
              {orderedColumns.map((c) => {
                // The identity anchor sits in this list like any other column —
                // same grip, same drag handlers, same position in the order. It
                // used to render above the loop as a greyed, undraggable row.
                // Only its CHECKBOX is inert: the column is mandatory, so there
                // is nothing to toggle. The row is not dimmed, because dimming
                // said "inert" about the whole row when only the tick is.
                const mandatory = c.key === anchorKey;
                return (
                <div
                  key={c.key}
                  draggable
                  onDragStart={() => setDragKey(c.key)}
                  onDragOver={(e) => e.preventDefault()}
                  onDrop={(e) => { e.preventDefault(); if (dragKey && dragKey !== c.key) reorderColumn(dragKey, c.key); setDragKey(null); }}
                  onDragEnd={() => setDragKey(null)}
                  className={`flex cursor-grab items-center gap-2 rounded-md px-1.5 py-1.5 text-sm hover:bg-accent ${dragKey === c.key ? 'opacity-40' : ''}`}
                >
                  <GripVertical className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
                  {/* A real <label> wrapping the box AND the name, so clicking
                      the name toggles the column. It used to be a bare <span>:
                      the only hit target was the 14px checkbox, while the row
                      showed `cursor-grab` — so the whole row looked interactive
                      and almost none of it was. A label does this natively, with
                      no click handler to double-fire against the input and no
                      loss of keyboard access. The mandatory column shows
                      `cursor-grab` instead: there is nothing to click on that
                      row, but there is still something to drag.

                      The two cursors are EXCLUSIVE, never both. There is no
                      tailwind-merge on this element, so a class list carrying
                      `cursor-pointer cursor-grab` would leave the winner to
                      whichever Tailwind happened to emit later in the sheet —
                      the same trap that let `focus:border-primary` quietly beat
                      `border-destructive` on the guarded inputs. */}
                  <label className={`flex min-w-0 flex-1 items-center gap-2 ${mandatory ? 'cursor-grab' : 'cursor-pointer'}`}>
                    <input
                      type="checkbox"
                      checked={mandatory || !hiddenCols.has(c.key)}
                      onChange={mandatory ? undefined : () => toggleColumn(c.key)}
                      readOnly={mandatory}
                      disabled={mandatory}
                      aria-label={mandatory ? `${columnLabel(c)} (always shown — drag to reorder)` : `Show ${columnLabel(c)}`}
                      className={`h-3.5 w-3.5 shrink-0 rounded border-input accent-primary ${mandatory ? '' : 'cursor-pointer'}`}
                    />
                    <span className="truncate">{columnLabel(c)}</span>
                  </label>
                </div>
                );
              })}
            </div>
          </PopoverContent>
        </Popover>
        {exportDataset && exportQuery && (
          <div className="shrink-0">
          <ExportMenu
            dataset={exportDataset}
            params={exportQuery}
            formats={exportFormats}
            icon={exportIcon}
            noun={countNoun}
            count={total}
            disabled={!!exportBlockedBecause}
            disabledReason={exportBlockedBecause}
          />
          </div>
        )}
        {/* Right cluster — live count · refresh · density zoom · fullscreen.
            These are fixed chrome — always present, never varying with the
            filters — so they belong on row 1 with the rest of it.
            `ml-auto` pins them to the trailing edge. That only works because
            the row does not WRAP at this width (see the row's own note): in a
            wrapping row, being a few pixels short drops the whole cluster
            onto a line of its own, which is what left a gap after Export and
            an almost-empty band beneath it. */}
        <div className="ml-auto flex shrink-0 items-center gap-1.5">
          {total !== null && (
            <span className="hidden px-1 text-sm tabular-nums text-muted-foreground sm:inline">
              {total} {countNoun}
            </span>
          )}
          <button
            type="button" aria-label="Refresh" title="Refresh"
            onClick={doRefresh}
            className="inline-flex h-9 w-9 items-center justify-center rounded-lg border border-border text-muted-foreground hover:bg-accent"
          >
            <RefreshCw className={`h-4 w-4 ${spinning ? 'animate-spin' : ''}`} />
          </button>
          <div className="inline-flex items-center rounded-lg border border-border">
            <button
              type="button" aria-label="Decrease row density" title="Zoom out"
              onClick={() => bumpZoom(-10)} disabled={zoom <= 70}
              className="inline-flex h-9 w-8 items-center justify-center text-muted-foreground hover:bg-accent disabled:opacity-40"
            >
              <Minus className="h-4 w-4" />
            </button>
            <span className="w-11 select-none text-center text-xs font-medium tabular-nums text-muted-foreground">{zoom}%</span>
            <button
              type="button" aria-label="Increase row density" title="Zoom in"
              onClick={() => bumpZoom(10)} disabled={zoom >= 130}
              className="inline-flex h-9 w-8 items-center justify-center text-muted-foreground hover:bg-accent disabled:opacity-40"
            >
              <Plus className="h-4 w-4" />
            </button>
          </div>
          <button
            type="button"
            aria-label={fullscreen ? 'Exit full screen' : 'Full screen'}
            title={fullscreen ? 'Exit full screen' : 'Full screen'}
            onClick={() => setFullscreen((v) => !v)}
            className="inline-flex h-9 w-9 items-center justify-center rounded-lg border border-border text-muted-foreground hover:bg-accent"
          >
            {fullscreen ? <Minimize2 className="h-4 w-4" /> : <Maximize2 className="h-4 w-4" />}
          </button>
        </div>
      </div>

      {/* ROW 2 — the filters that VARY.
          A separate row on purpose. These used to sit inline with the search
          box and the Filters/Columns/Export buttons, so adding a facet
          re-flowed the whole bar: the search narrowed and the buttons
          shuffled along. Giving the variable controls their own wrapping row
          means row 1 keeps identical geometry on every page and at every
          filter count — which is also what makes Leads, Opportunities,
          Contacts and Accounts read as the same screen.
          Rendered only when it has something in it, so a grid with no
          filters showing has no empty band under its toolbar. */}
      {(attention || toolbarActions || visibleFacets.length > 0 || dateRangeLabel || anyFilterActive) && (
        <div className="flex flex-wrap items-center gap-2.5">
          {attention && (
            <button
              type="button"
              onClick={() => { setAttentionActive((v) => !v); setPage(1); }}
              title={attention.title}
              aria-pressed={attentionActive}
              className={`inline-flex items-center gap-1.5 rounded-lg border px-3 py-2 text-sm font-medium transition-colors ${
                attentionActive
                  ? 'border-warning/40 bg-warning/15 text-warning'
                  : 'border-warning/30 bg-warning/5 text-warning hover:bg-warning/10'
              }`}
            >
              <AlertTriangle className="h-4 w-4" />
              {attention.label}
              {attention.count !== null && (
                <span className="ml-0.5 inline-flex min-w-[1.25rem] items-center justify-center rounded-full bg-warning/20 px-1.5 text-xs font-semibold tabular-nums">
                  {attention.count}
                </span>
              )}
            </button>
          )}
          {toolbarActions}
          {visibleFacets.map((f) => (
            <div key={f.key}>
              {f.render ? f.render(facetValues[f.key] ?? '', (v) => setFacet(f.key, v)) : (
                <FacetFilter
                  config={f}
                  value={facetValues[f.key] ?? ''}
                  onChange={(v) => setFacet(f.key, v)}
                />
              )}
            </div>
          ))}
          {dateRangeLabel && (
            <DateRangeFilter
              label={dateRangeLabel}
              value={range}
              onChange={(v) => { setRange(v); setPage(1); }}
            />
          )}
            {/* Clear filters — lives with the filters it clears, at the end of
                this row. Shown only when at least one filter this grid owns is set
                (keyword + date range + facet selections). */}
            {anyFilterActive && (
              <button
                type="button"
                onClick={clearAllFilters}
                title="Clear all filters (keyword, date range, and every selected value)"
                className="inline-flex items-center gap-1.5 rounded-lg border border-border px-3 py-2 text-sm font-medium text-muted-foreground hover:bg-accent hover:text-foreground"
              >
                <FilterX className="h-4 w-4" /> Clear filters
              </button>
            )}
        </div>
      )}

      {selectable && bulkActions && selected.size > 0 && (
        <div className="flex flex-wrap items-center gap-3 rounded-lg border border-primary/30 bg-primary/5 px-3 py-2 text-sm">
          <span className="font-medium tabular-nums text-foreground">{selected.size} selected</span>
          <button onClick={clearSelection} className="text-xs text-muted-foreground hover:text-foreground hover:underline">
            Clear
          </button>
          <div className="ml-auto flex items-center gap-2">
            {bulkActions({ keys: [...selected], clear: clearSelection, refetch })}
          </div>
        </div>
      )}

      <div className="rounded-xl border border-border/60 bg-card shadow-card" style={{ zoom: zoom / 100 } as CSSProperties}>
        <RemoteBoundary state={state} loadingRows={8}>
          {(data) => (
            <DataTable<T>
              columns={gridColumns}
              rows={data.rows}
              rowKey={rowKey}
              onRowClick={onRowClick}
              sort={sort}
              onSort={onSort}
              facetOptions={facetOptionsMap}
              // The date funnel has no facet key of its own, so its "is this
              // filtered" badge is synthesised from the range state.
              facetValues={
                dateRangeLabel
                  ? { ...activeFacets, [dateColumnKey]: range.preset !== 'any' ? range.preset : '' }
                  : activeFacets
              }
              facetLabels={facetLabelMap}
              headerBodies={headerBodyMap}
              headerSummaries={headerSummaryMap}
              onFacetChange={setFacet}
              selectable={selectable}
              selectedKeys={selected}
              onToggleRow={toggleRow}
              onTogglePage={togglePage}
              dense
              storageScope={userId ?? undefined}
              emptyTitle={emptyTitle}
              emptyMessage={effectiveEmptyMessage}
              pagination={{ page, pageSize, total: data.total, onPageChange: setPage }}
            />
          )}
        </RemoteBoundary>
      </div>
    </div>
  );
}

export default EntityGrid;
