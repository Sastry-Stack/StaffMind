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
    expect(atState(null).current).toBe('/opportunities');
    expect(atState({}).current).toBe('/opportunities');
  });

  it('refuses anything that is not a rooted in-app path', () => {
    expect(atState({ returnTo: 'https://evil.example.com' }).current).toBe('/opportunities');
    expect(atState({ returnTo: '//evil.example.com' }).current).toBe('/opportunities');
    expect(atState({ returnTo: 'opportunities' }).current).toBe('/opportunities');
    expect(atState({ returnTo: 42 }).current).toBe('/opportunities');
  });
});
