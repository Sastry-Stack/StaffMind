/**
 * The session-scoped view state — the filters themselves.
 *
 * The defect: applying a filter, opening a record and coming back landed on
 * an UNFILTERED list. The page-level URL params survived (Phase 2's
 * `returnTo`), but the grid's own keyword, sort, range, facets and page lived
 * in plain `useState` and died with the unmount. To the user those are not
 * two tiers — they filtered to twelve deals and came back to sixty-seven.
 */
import { describe, it, expect } from 'vitest';
import { gridViewKey, parseGridView, gridViewIsMeaningful } from './gridPrefs';

describe('gridViewKey', () => {
  it('scopes per user AND per grid', () => {
    expect(gridViewKey('opportunities', 'u1')).toBe('grid-view:u1:opportunities');
    expect(gridViewKey('leads', 'u1')).not.toBe(gridViewKey('opportunities', 'u1'));
    // Two accounts on one browser must never inherit each other's filters.
    expect(gridViewKey('leads', 'u1')).not.toBe(gridViewKey('leads', 'u2'));
  });

  it('falls back to anon rather than colliding on undefined', () => {
    expect(gridViewKey('leads', null)).toBe('grid-view:anon:leads');
  });
});

describe('parseGridView', () => {
  it('round-trips a stored selection', () => {
    const v = parseGridView(JSON.stringify({
      q: 'acme', sortKey: 'tcv', sortOrder: 'asc',
      rangePreset: 'quarter', rangeFrom: '2026-01-01', rangeTo: '2026-03-31',
      facets: { stage: 'qualifying,proposing' }, page: 3,
    }));
    expect(v).toEqual({
      q: 'acme', sortKey: 'tcv', sortOrder: 'asc',
      rangePreset: 'quarter', rangeFrom: '2026-01-01', rangeTo: '2026-03-31',
      facets: { stage: 'qualifying,proposing' }, page: 3,
    });
  });

  it('treats absent or corrupt storage as NO restore, never a broken grid', () => {
    // A thrown parse here would blank the list on mount, which is a far worse
    // failure than simply not restoring.
    expect(parseGridView(null)).toBeNull();
    expect(parseGridView('not json')).toBeNull();
    expect(parseGridView('"a string"')).toBeNull();
    expect(parseGridView('123')).toBeNull();
  });

  it('coerces wrong-typed fields instead of trusting them', () => {
    const v = parseGridView(JSON.stringify({
      q: 42, sortOrder: 'sideways', page: -5, facets: { ok: 'yes', bad: 7 },
    }));
    expect(v!.q).toBe('');
    expect(v!.sortOrder).toBe('desc');   // the grid's own default
    expect(v!.page).toBe(1);             // never a negative page
    expect(v!.facets).toEqual({ ok: 'yes' });
  });
});

describe('gridViewIsMeaningful', () => {
  it('is false for a view that narrows nothing', () => {
    // Restoring all-defaults would pin page 1 over a deep link for no gain.
    expect(gridViewIsMeaningful(parseGridView('{}'))).toBe(false);
    expect(gridViewIsMeaningful(null)).toBe(false);
  });

  it('is true for anything the user would notice losing', () => {
    const cases = [
      { q: 'acme' },
      { facets: { stage: 'qualifying' } },
      { rangeFrom: '2026-01-01' },
      { rangePreset: 'quarter' },
      { page: 2 },
    ];
    for (const c of cases) {
      expect(gridViewIsMeaningful(parseGridView(JSON.stringify(c)))).toBe(true);
    }
  });

  it('does not count an empty facet value as a filter', () => {
    // Unticking the last value leaves the key behind with ''; that is not a
    // filter and must not make a cleared grid look restorable.
    expect(gridViewIsMeaningful(parseGridView(JSON.stringify({ facets: { stage: '' } })))).toBe(false);
  });
});
