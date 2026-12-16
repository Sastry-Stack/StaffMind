/**
 * Grid preference storage — user-scoped, per-grid, localStorage-backed.
 *
 * Column show/hide, order, density zoom and filter-visibility are PER USER PER
 * GRID. The storage key embeds the user id so two accounts sharing one browser
 * (a demo box, a shared kiosk, a dev hopping between rep/exec logins) never
 * inherit each other's layout — the bug the old unscoped `grid-columns:leads`
 * keys had.
 *
 * A returning user with a pre-scoping (legacy, unscoped) setup is migrated
 * forward by a read-through fallback: read the scoped key first, else the
 * legacy key. Writes ALWAYS go to the scoped key, so the first interaction
 * pins the pref to the user for good. (On a shared browser a brand-new user's
 * first render may read a leftover legacy layout once; it self-heals on their
 * first change. New machines have no legacy key and get clean per-user
 * defaults immediately.)
 */

export type GridPrefKind = 'columns' | 'colorder' | 'zoom' | 'filters';

/** The user-scoped, per-grid key. `anon` when there is no signed-in user. */
export function gridPrefKey(kind: GridPrefKind, entity: string, userId?: string | null): string {
  return `grid-${kind}:${userId || 'anon'}:${entity}`;
}

/** The pre-scoping key shape (read-only — the migration source). */
export function legacyGridPrefKey(kind: GridPrefKind, entity: string): string {
  return `grid-${kind}:${entity}`;
}

/** Minimal storage surface so the helpers are unit-testable without a DOM. */
export interface KeyValueStore {
  getItem(key: string): string | null;
}

/** Raw stored string for a pref: scoped key first, then the legacy fallback. */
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

/** Parse a stored JSON string[] safely; null on absent/garbage/non-array. */
export function parseStringList(raw: string | null): string[] | null {
  if (raw == null) return null;
  try {
    const v = JSON.parse(raw);
    return Array.isArray(v) ? v.filter((x): x is string => typeof x === 'string') : null;
  } catch {
    return null;
  }
}

/** Only the fields the seeding helpers read off a column. */
export interface ColumnSeed {
  key: string;
  defaultHidden?: boolean;
}

/**
 * The initial hidden-column set for a grid. A stored choice (parsed list —
 * possibly empty) is authoritative and honoured exactly, so existing users are
 * never overridden. With no stored choice (first visit) the curated
 * `defaultHidden` set is used, so the grid opens on its 5–6 most useful fields.
 */
export function initialHiddenColumns(columns: ColumnSeed[], stored: string[] | null): Set<string> {
  if (stored) return new Set(stored);
  return defaultHiddenColumns(columns);
}

/** The curated default hidden set (also the target of "Reset to defaults"). */
export function defaultHiddenColumns(columns: ColumnSeed[]): Set<string> {
  return new Set(columns.filter((c) => c.defaultHidden).map((c) => c.key));
}

/**
 * The column keys in display order, given a stored order.
 *
 * Two rules, both of which used to live inline in EntityGrid:
 *
 * 1. Keys the stored order does not mention append at the END in their natural
 *    (declaration) order, so a newly-added column shows up rather than
 *    vanishing, and an EMPTY stored order reproduces declaration order exactly.
 * 2. The identity anchor — `keys[0]`, the clickable name column — is restored
 *    to the FRONT of any stored order that omits it. Every order saved before
 *    the anchor became reorderable lists only the other columns, so rule 1
 *    alone would demote the name column to last for every existing user on
 *    their first load. An order saved since always contains the anchor and is
 *    passed through untouched.
 *
 * Stored keys the grid no longer has are dropped (a renamed or removed column
 * must not leave a hole).
 */
export function orderedColumnKeys(keys: string[], stored: string[]): string[] {
  const anchor = keys[0];
  const order =
    anchor && stored.length > 0 && !stored.includes(anchor) ? [anchor, ...stored] : stored;
  return [
    ...order.filter((k) => keys.includes(k)),
    ...keys.filter((k) => !order.includes(k)),
  ];
}

// ── Session view state: the filters themselves ──────────────────────────────
//
// Columns/order/zoom above are LAYOUT and live in localStorage — they are a
// preference, and a user expects them next week. The filter SELECTION is not
// that. Opening a deal and coming back must keep it; opening the app on
// Monday should not still be filtered to the thing you were looking at on
// Friday, with no clue why the list looks short.
//
// So this is sessionStorage: per tab, gone when the tab closes. Same
// user+entity scoping as the layout keys, for the same reason.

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

/** Parse a stored view; null on absent/garbage/wrong shape — never throws, so
 *  a corrupt key degrades to "no restore" rather than a blank grid. */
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

/** True when a restored view would actually narrow anything. A stored view of
 *  all-defaults is not worth restoring and must not, for instance, pin page 1
 *  over a deep link. */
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
