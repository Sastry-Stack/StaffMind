
export type GridPrefKind = 'columns' | 'colorder' | 'zoom' | 'filters';

export function gridPrefKey(kind: GridPrefKind, entity: string, userId?: string | null): string {
  return `grid-${kind}:${userId || 'anon'}:${entity}`;
}

export function legacyGridPrefKey(kind: GridPrefKind, entity: string): string {
  return `grid-${kind}:${entity}`;
}

export interface KeyValueStore {
  getItem(key: string): string | null;
}

export function readGridPref(
  store: KeyValueStore,
  kind: GridPrefKind,
  entity: string,
  userId?: string | null,
): string | null {
  const scoped = store.getItem(gridPrefKey(kind, entity, userId));
  if (scoped != null) return scoped;
  return store.getItem(legacyGridPrefKey(kind, entity));
}

export function parseStringList(raw: string | null): string[] | null {
  if (raw == null) return null;
  try {
    const v = JSON.parse(raw);
    return Array.isArray(v) ? v.filter((x): x is string => typeof x === 'string') : null;
  } catch {
    return null;
  }
}

export interface ColumnSeed {
  key: string;
  defaultHidden?: boolean;
}

export function initialHiddenColumns(columns: ColumnSeed[], stored: string[] | null): Set<string> {
  if (stored) return new Set(stored);
  return defaultHiddenColumns(columns);
}

export function defaultHiddenColumns(columns: ColumnSeed[]): Set<string> {
  return new Set(columns.filter((c) => c.defaultHidden).map((c) => c.key));
}

export function orderedColumnKeys(keys: string[], stored: string[]): string[] {
  const anchor = keys[0];
  const order =
    anchor && stored.length > 0 && !stored.includes(anchor) ? [anchor, ...stored] : stored;
  return [
    ...order.filter((k) => keys.includes(k)),
    ...keys.filter((k) => !order.includes(k)),
  ];
}


export interface GridViewState {
  q: string;
  sortKey: string;
  sortOrder: 'asc' | 'desc';
  rangePreset: string;
  rangeFrom: string | null;
  rangeTo: string | null;
  facets: Record<string, string>;
  page: number;
}

export function gridViewKey(entity: string, userId?: string | null): string {
  return `grid-view:${userId || 'anon'}:${entity}`;
}

export function parseGridView(raw: string | null): GridViewState | null {
  if (raw == null) return null;
  try {
    const v = JSON.parse(raw) as Partial<GridViewState>;
    if (!v || typeof v !== 'object') return null;
    const facets = v.facets && typeof v.facets === 'object' ? v.facets : {};
    return {
      q: typeof v.q === 'string' ? v.q : '',
      sortKey: typeof v.sortKey === 'string' ? v.sortKey : '',
      sortOrder: v.sortOrder === 'asc' ? 'asc' : 'desc',
      rangePreset: typeof v.rangePreset === 'string' ? v.rangePreset : 'any',
      rangeFrom: typeof v.rangeFrom === 'string' ? v.rangeFrom : null,
      rangeTo: typeof v.rangeTo === 'string' ? v.rangeTo : null,
      facets: Object.fromEntries(
        Object.entries(facets).filter(
          ([k, val]) => typeof k === 'string' && typeof val === 'string',
        ),
      ) as Record<string, string>,
      page: Number.isFinite(v.page) && (v.page as number) > 0 ? (v.page as number) : 1,
    };
  } catch {
    return null;
  }
}

export function gridViewIsMeaningful(v: GridViewState | null): boolean {
  if (!v) return false;
  return (
    !!v.q ||
    !!v.rangeFrom ||
    !!v.rangeTo ||
    (v.rangePreset !== 'any' && v.rangePreset !== '') ||
    Object.values(v.facets).some(Boolean) ||
    v.page > 1
  );
}
