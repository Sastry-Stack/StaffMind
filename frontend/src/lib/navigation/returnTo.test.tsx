/**
 * Carrying a filtered list across a trip to a record page.
 *
 * The bug: `pages/Opportunities.tsx` puts its filters in the query string on
 * purpose so the view survives, and then `DealDetail`'s breadcrumb, Back pill
 * and post-delete redirect each hard-coded `/opportunities` and dropped it.
 * Browser-Back worked; the in-app Back button did not.
 */
import { describe, it, expect } from 'vitest';
import { renderHook } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import type { ReactNode } from 'react';
import { returnToState, useReturnTo } from './returnTo';

const atState = (state: unknown) => {
  const wrapper = ({ children }: { children: ReactNode }) => (
    <MemoryRouter initialEntries={[{ pathname: '/deals/abc', state }]}>
      {children}
    </MemoryRouter>
  );
  return renderHook(() => useReturnTo('/opportunities'), { wrapper }).result;
};

describe('returnToState', () => {
  it('captures the path AND the query, because the query IS the view', () => {
    const s = returnToState({ pathname: '/opportunities', search: '?filter=mine&heat=hot' });
    expect(s.state.returnTo).toBe('/opportunities?filter=mine&heat=hot');
  });

  it('handles a list with no filters applied', () => {
    expect(returnToState({ pathname: '/opportunities', search: '' }).state.returnTo)
      .toBe('/opportunities');
  });
});

describe('useReturnTo', () => {
  it('returns the remembered view', () => {
    expect(atState({ returnTo: '/opportunities?filter=mine' }).current)
      .toBe('/opportunities?filter=mine');
  });

  it('falls back when the record was not opened from a list', () => {
    // Today, global search, a pasted link, a browser reload onto the deal —
    // a record page must never depend on having been reached a certain way.
    expect(atState(null).current).toBe('/opportunities');
    expect(atState({}).current).toBe('/opportunities');
  });

  it('refuses anything that is not a rooted in-app path', () => {
    // History state is not meaningfully attacker-controlled here, but this
    // value is handed straight to `<Link to=…>`. An absolute URL would make
    // it an open redirect, and the helper is shared — the next page to adopt
    // it inherits whatever this allows.
    expect(atState({ returnTo: 'https://evil.example.com' }).current).toBe('/opportunities');
    expect(atState({ returnTo: '//evil.example.com' }).current).toBe('/opportunities');
    expect(atState({ returnTo: 'opportunities' }).current).toBe('/opportunities');
    expect(atState({ returnTo: 42 }).current).toBe('/opportunities');
  });
});
