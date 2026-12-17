import * as React from 'react';
import { ChevronLeft, ChevronRight, ChevronUp, ChevronDown, ChevronsUpDown, Filter } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import { cn } from '@/lib/utils';
import { POPOVER_FIT, popoverMaxHeight } from './popoverFit';
import { EmptyState, ErrorState, LoadingState } from './states';
import { FacetValueList, splitCsv } from './FacetFilter';

export interface Column<T> {
  key: string;
  header: React.ReactNode;
  cell: (row: T, index: number) => React.ReactNode;
  align?: 'left' | 'right' | 'center';
  width?: string;
  maxWidthPx?: number;
  hideOnMobile?: boolean;
  hideBelow?: 'sm' | 'md' | 'lg' | 'xl';
  defaultHidden?: boolean;
  className?: string;
  sortKey?: string;
  filterKey?: string;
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
  selectable?: boolean;
  selectedKeys?: Set<string>;
  onToggleRow?: (key: string) => void;
  onTogglePage?: (keys: string[], allSelected: boolean) => void;
  loading?: boolean;
  error?: string | null;
  onRetry?: () => void;
  emptyTitle?: string;
  emptyMessage?: string;
  pagination?: Pagination;
  sort?: SortState | null;
  onSort?: (sortKey: string) => void;
  facetOptions?: Record<string, FacetOption[]>;
  facetValues?: Record<string, string>;
  facetLabels?: Record<string, string>;
  headerBodies?: Record<string, (value: string, onChange: (v: string) => void) => React.ReactNode>;
  headerSummaries?: Record<string, (value: string) => string>;
  onFacetChange?: (key: string, value: string) => void;
  dense?: boolean;
  storageScope?: string;
  className?: string;
}

export interface FacetOption { value: string; label: string }

function HeaderFilter({ label, options, value, onChange, body, summary }: {
  label: string;
  options: FacetOption[];
  value: string;
  onChange: (v: string) => void;
  body?: (value: string, onChange: (v: string) => void) => React.ReactNode;
  summary?: (value: string) => string;
}) {
  const [open, setOpen] = React.useState(false);
  const [draft, setDraft] = React.useState(value);
  const count = body ? (value ? 1 : 0) : splitCsv(value).length;
  const onOpenChange = (o: boolean) => {
    if (o) {
      setDraft(value);
      setOpen(true);
    } else {
      setOpen(false);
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

const HIDE_BELOW_CLASS: Record<string, string> = {
  sm: 'hidden sm:table-cell',
  md: 'hidden md:table-cell',
  lg: 'hidden lg:table-cell',
  xl: 'hidden xl:table-cell',
};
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
    try { localStorage.setItem(resizeStorageKey, JSON.stringify(widthsRef.current)); } catch { }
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
                  const cellTitle = typeof content === 'string' || typeof content === 'number'
                    ? String(content)
                    : undefined;
                  return (
                    <td
                      key={col.key}
                      style={eff ? { maxWidth: eff, width: colWidths[col.key] ?? undefined } : undefined}
                      className={cn(
                        cellPad, 'align-middle whitespace-nowrap', alignClass(col.align),
                        hideClass(col), col.className,
                      )}
                    >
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
