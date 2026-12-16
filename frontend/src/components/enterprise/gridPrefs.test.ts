import { describe, it, expect } from 'vitest';
import {
  gridPrefKey,
  legacyGridPrefKey,
  readGridPref,
  parseStringList,
  initialHiddenColumns,
  defaultHiddenColumns,
  orderedColumnKeys,
  type KeyValueStore,
} from './gridPrefs';

const fakeStore = (seed: Record<string, string> = {}): KeyValueStore => {
  const m = new Map(Object.entries(seed));
  return { getItem: (k) => (m.has(k) ? (m.get(k) as string) : null) };
};

describe('gridPrefKey', () => {
  it('embeds the user id so two accounts on one browser never collide', () => {
    expect(gridPrefKey('columns', 'opportunities', 'u1')).toBe('grid-columns:u1:opportunities');
    expect(gridPrefKey('columns', 'opportunities', 'u2')).toBe('grid-columns:u2:opportunities');
    expect(gridPrefKey('columns', 'opportunities', 'u1')).not.toBe(
      gridPrefKey('columns', 'opportunities', 'u2'),
    );
  });

  it('falls back to an anon scope when there is no user', () => {
    expect(gridPrefKey('zoom', 'leads', null)).toBe('grid-zoom:anon:leads');
    expect(gridPrefKey('zoom', 'leads', undefined)).toBe('grid-zoom:anon:leads');
  });

  it('legacy key is the pre-scoping shape (read-only migration source)', () => {
    expect(legacyGridPrefKey('columns', 'accounts')).toBe('grid-columns:accounts');
  });
});

describe('readGridPref', () => {
  it('prefers the user-scoped value over the legacy one', () => {
    const store = fakeStore({
      'grid-columns:u1:opportunities': '["region"]',
      'grid-columns:opportunities': '["contact"]',
    });
    expect(readGridPref(store, 'columns', 'opportunities', 'u1')).toBe('["region"]');
  });

  it('migrates a returning user forward from the legacy key when no scoped value exists', () => {
    const store = fakeStore({ 'grid-columns:opportunities': '["contact"]' });
    expect(readGridPref(store, 'columns', 'opportunities', 'u1')).toBe('["contact"]');
  });

  it('does not leak one user scoped value to another user', () => {
    const store = fakeStore({ 'grid-columns:u1:opportunities': '["region"]' });
    // u2 has no scoped value and there is no legacy value → null (they get defaults)
    expect(readGridPref(store, 'columns', 'opportunities', 'u2')).toBeNull();
  });
});

describe('parseStringList', () => {
  it('parses a JSON string array', () => {
    expect(parseStringList('["a","b"]')).toEqual(['a', 'b']);
  });
  it('returns an empty array as-is (a real "nothing hidden" choice)', () => {
    expect(parseStringList('[]')).toEqual([]);
  });
  it('returns null for absent or garbage input', () => {
    expect(parseStringList(null)).toBeNull();
    expect(parseStringList('not json')).toBeNull();
    expect(parseStringList('{"a":1}')).toBeNull();
  });
});

describe('initialHiddenColumns', () => {
  const cols = [
    { key: 'name' },
    { key: 'account' },
    { key: 'region', defaultHidden: true },
    { key: 'contact', defaultHidden: true },
  ];

  it('seeds from defaultHidden flags on a first visit (no stored choice)', () => {
    expect([...initialHiddenColumns(cols, null)].sort()).toEqual(['contact', 'region']);
  });

  it('honours a stored choice exactly, ignoring defaultHidden', () => {
    expect([...initialHiddenColumns(cols, ['account'])]).toEqual(['account']);
  });

  it('honours an explicit empty stored choice (user un-hid everything)', () => {
    expect([...initialHiddenColumns(cols, [])]).toEqual([]);
  });
});

describe('defaultHiddenColumns', () => {
  it('returns just the defaultHidden set (for Reset to defaults)', () => {
    const cols = [{ key: 'name' }, { key: 'region', defaultHidden: true }];
    expect([...defaultHiddenColumns(cols)]).toEqual(['region']);
  });
});

describe('orderedColumnKeys', () => {
  // The grid declares its columns name-first; `keys[0]` is the identity anchor.
  const KEYS = ['name', 'account', 'stage', 'value'];

  it('reproduces declaration order when nothing is stored', () => {
    // Rule 4 of the UAT: with no saved order the identity column is still the
    // first column the user sees.
    expect(orderedColumnKeys(KEYS, [])).toEqual(['name', 'account', 'stage', 'value']);
  });

  it('honours a stored order that moves the anchor, including to last', () => {
    // Rule 1: every column is movable, the identity column included. This is
    // the whole point of the enhancement — it must not be quietly re-pinned.
    expect(orderedColumnKeys(KEYS, ['account', 'name', 'stage', 'value']))
      .toEqual(['account', 'name', 'stage', 'value']);
    expect(orderedColumnKeys(KEYS, ['account', 'stage', 'value', 'name']))
      .toEqual(['account', 'stage', 'value', 'name']);
  });

  it('restores the anchor to the front of an order saved before it was movable', () => {
    // THE MIGRATION. Every order stored while the anchor was pinned lists only
    // the other columns. Without this, the append-unknown-at-the-end rule would
    // put the name column LAST for every existing user on their first load —
    // a silent layout change nobody asked for.
    expect(orderedColumnKeys(KEYS, ['stage', 'account', 'value']))
      .toEqual(['name', 'stage', 'account', 'value']);
  });

  it('appends a newly-added column at the end rather than dropping it', () => {
    expect(orderedColumnKeys([...KEYS, 'owner'], ['name', 'stage', 'account', 'value']))
      .toEqual(['name', 'stage', 'account', 'value', 'owner']);
  });

  it('drops stored keys the grid no longer has', () => {
    // A view saved before a column was renamed must degrade to a working
    // layout, not leave a hole.
    expect(orderedColumnKeys(KEYS, ['name', 'gone', 'stage'])).toEqual(['name', 'stage', 'account', 'value']);
  });

  it('survives a grid with no columns at all', () => {
    expect(orderedColumnKeys([], ['name'])).toEqual([]);
  });
});
