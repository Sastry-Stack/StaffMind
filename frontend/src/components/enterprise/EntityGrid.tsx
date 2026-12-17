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

export interface GridFilterState {
  q: string;
  sort: string;
  order: 'asc' | 'desc';
  dateFrom: string | null;
  dateTo: string | null;
  facets: Record<string, string>;
  attentionActive?: boolean;
}

export interface EntityGridProps<T> {
  queryKey: readonly unknown[];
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
  searchable?: boolean;
  dateRangeLabel?: string;
  dateRangeField?: 'instant' | 'calendar';
  dateRangeColumnKey?: string;
  facets?: FacetConfig[];
  externalFacets?: Record<string, string>;
  savedViewsEntity?: string;
  savedViewsNoun?: string;
  deepLinked?: boolean;
  emptyTitle?: string;
  emptyMessage?: string;
  exportDataset?: ExportDataset;
  exportParams?: (f: GridFilterState) => Record<string, unknown>;
  exportFormats?: ExportFormat[];
  exportIcon?: LucideIcon;
  exportDisabledReason?: (f: GridFilterState) => string | null;
  selectable?: boolean;
  bulkActions?: (ctx: { keys: string[]; clear: () => void; refetch: () => void }) => ReactNode;
  attention?: { label: string; title?: string; count: number | null };
  toolbarActions?: ReactNode;
  rowActions?: (row: T, ctx: { refetch: () => void }) => ReactNode;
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
  const { user } = useAuth();
  const userId = user?.id ?? null;
  const entity = String(queryKey[0] ?? 'grid');

  const restored = (() => {
    if (deepLinked) return null;
    try {
      const v = parseGridView(sessionStorage.getItem(gridViewKey(entity, userId)));
      return gridViewIsMeaningful(v) ? v : null;
    } catch { return null; }
  })();

  const [q, setQ] = useState(() => restored?.q ?? '');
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
  const [reloadNonce, setReloadNonce] = useState(0);
  const refetch = () => setReloadNonce((n) => n + 1);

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
      try { localStorage.setItem(zoomStorageKey, String(next)); } catch { }
      return next;
    });
  const [attentionActive, setAttentionActive] = useState(false);
  const [fullscreen, setFullscreen] = useState(false);
  const [spinning, setSpinning] = useState(false);

  const colStorageKey = gridPrefKey('columns', entity, userId);
  const persistHidden = (next: Set<string>) => {
    try { localStorage.setItem(colStorageKey, JSON.stringify([...next])); } catch { }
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

  const anchorKey = columns[0]?.key;
  const orderStorageKey = gridPrefKey('colorder', entity, userId);
  const [colOrder, setColOrder] = useState<string[]>(
    () => parseStringList(readGridPref(localStorage, 'colorder', entity, userId)) ?? [],
  );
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
    try { localStorage.setItem(orderStorageKey, JSON.stringify(next)); } catch { }
    setColOrder(next);
  };
  const defaultHidden = defaultHiddenColumns(columns);
  const columnsCustomized =
    colOrder.length > 0 ||
    hiddenCols.size !== defaultHidden.size ||
    [...hiddenCols].some((k) => !defaultHidden.has(k));
  const resetColumns = () => {
    setHiddenCols(defaultHidden);
    persistHidden(defaultHidden);
    setColOrder([]);
    try { localStorage.removeItem(orderStorageKey); } catch { }
  };
  const [dragKey, setDragKey] = useState<string | null>(null);

  const visibleColumns = orderedColumns.filter((c) => c.key === anchorKey || !hiddenCols.has(c.key));

  const externalKey = externalFacets
    ? Object.entries(externalFacets).filter(([, v]) => v).map(([k, v]) => `${k}:${v}`).sort().join('|')
    : '';
  const facetKey = `${(facets ?? []).map((f) => `${f.key}:${facetValues[f.key] ?? ''}`).join('|')}||ext:${externalKey}`;
  const activeFacets: Record<string, string> = {};
  for (const f of facets ?? []) {
    const v = facetValues[f.key];
    if (v) activeFacets[f.key] = v;
  }
  if (externalFacets) {
    for (const [k, v] of Object.entries(externalFacets)) {
      if (v) activeFacets[k] = v;
    }
  }
  const setFacet = (key: string, v: string) => {
    setFacetValues((prev) => ({ ...prev, [key]: v }));
    setPage(1);
  };

  const anyFilterActive =
    !!debouncedQ || !!q || !!range.from || !!range.to ||
    Object.values(facetValues).some(Boolean);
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
    } catch { }
  }, [deepLinked, entity, userId, debouncedQ, sort.key, sort.order,
      range.preset, range.from, range.to, facetValues, page]);

  const clearAllFilters = () => {
    setQ('');
    setDebouncedQ('');
    setRange(EMPTY_RANGE);
    setFacetValues({});
    setPage(1);
    try { sessionStorage.removeItem(gridViewKey(entity, userId)); } catch { }
  };

  const [activeSavedView, setActiveSavedView] =
    useState<SavedViewRecord | null>(null);

  const effectiveEmptyMessage =
    activeSavedView && activeSavedView.is_mine === false
      ? `No ${savedViewsNoun ?? entity} match this view. It was shared by `
        + `${activeSavedView.owner_name ?? 'a colleague'} and may filter on `
        + `data you do not have access to.`
      : emptyMessage;

  const currentViewPayload = (): SavedViewPayload => ({
    q,
    sort: sort.key,
    order: sort.order,
    date_preset: range.preset,
    date_from: range.from,
    date_to: range.to,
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
    setDebouncedQ(v.q ?? '');
    if (v.sort) setSort({ key: v.sort, order: v.order === 'asc' ? 'asc' : 'desc' });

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

    const known = new Set(columns.map((c) => c.key));
    const hidden = new Set((v.hidden_columns ?? []).filter((k) => known.has(k)));
    setHiddenCols(hidden);
    persistHidden(hidden);
    const order = (v.column_order ?? []).filter((k) => known.has(k));
    setColOrder(order);
    try { localStorage.setItem(orderStorageKey, JSON.stringify(order)); } catch { }

    setPage(1);
  };

  const clearToDefaults = () => {
    clearAllFilters();
    setAttentionActive(false);
    resetColumns();
  };

  const facetOptionsMap: Record<string, { value: string; label: string }[]> = {};
  const facetLabelMap: Record<string, string> = {};
  const headerBodyMap: Record<string, (v: string, on: (x: string) => void) => React.ReactNode> = {};
  const headerSummaryMap: Record<string, (v: string) => string> = {};
  for (const f of facets ?? []) {
    if (f.headerBody) {
      headerBodyMap[f.key] = f.headerBody;
      facetLabelMap[f.key] = f.label;
      if (f.summarize) headerSummaryMap[f.key] = f.summarize;
      continue;
    }
    if (!f.render && f.multi !== false && f.options && f.options.length > 0) {
      facetOptionsMap[f.key] = f.options;
      facetLabelMap[f.key] = f.label;
    }
  }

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
      try { localStorage.setItem(filterStorageKey, JSON.stringify([...next])); } catch { }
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

  const apiRange = dateRangeField === 'calendar'
    ? { from: range.from, to: range.to }
    : instantRangeToUtc(range.from, range.to);
  const tzKey = dateRangeField === 'calendar' ? 'cal' : getUserTimeZone();

  const exportFilterState: GridFilterState = {
    q: debouncedQ, sort: sort.key, order: sort.order,
    dateFrom: apiRange.from, dateTo: apiRange.to,
    facets: activeFacets, attentionActive,
  };

  const state = useRemoteData<EntityGridPage<T>>(
    [...queryKey, debouncedQ, sort.key, sort.order, range.from, range.to, tzKey, facetKey, page, reloadNonce, attentionActive],
    () => fetchPage({ ...exportFilterState, page, pageSize }),
  );

  const onSort = (key: string) => {
    setSort((s) => (s.key === key ? { key, order: s.order === 'asc' ? 'desc' : 'asc' } : { key, order: 'asc' }));
    setPage(1);
  };

  const total = state.status === 'ok' || state.status === 'partial' ? state.data.total : null;
  const countNoun = countLabel ?? String(queryKey[0] ?? 'records');
  const doRefresh = () => {
    state.retry();
    setSpinning(true);
    window.setTimeout(() => setSpinning(false), 700);
  };
  useEffect(() => {
    if (!fullscreen) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') setFullscreen(false); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [fullscreen]);

  const gridColumns: Column<T>[] = rowActions
    ? [...visibleColumns, {
        key: '__actions', header: 'Actions', align: 'right',
        cell: (row: T) => rowActions(row, { refetch }),
      }]
    : visibleColumns;

  const exportFields = visibleColumns.flatMap((c) =>
    c.exportField ? (Array.isArray(c.exportField) ? c.exportField : [c.exportField]) : [],
  );

  const exportQuery = exportParams
    ? {
        ...exportParams(exportFilterState),
        columns: exportFields.length ? exportFields.join(',') : undefined,
      }
    : null;
  const exportBlockedBecause = exportDisabledReason?.(exportFilterState) ?? null;

  return (
    <div className={fullscreen
      ? 'fixed inset-0 z-50 space-y-3 overflow-auto bg-background p-4'
      : 'min-w-0 space-y-3'}>
      <div className="flex flex-wrap items-center gap-2.5 xl:flex-nowrap">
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
            <DropdownMenuContent
              align="end"
              {...POPOVER_FIT}
              className="max-w-[16rem] overflow-y-auto"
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
