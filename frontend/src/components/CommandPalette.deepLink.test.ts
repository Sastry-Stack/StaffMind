import { describe, it, expect } from 'vitest';

import { __hitHref } from './CommandPalette';
import type { SearchHit } from '@/lib/api/endpoints';

const hit = (type: SearchHit['type'], id: string): SearchHit =>
  ({ type, id, title: 'x' });

describe('global search deep-links', () => {
  it('opens an account, a contact and a lead by id', () => {
    expect(__hitHref(hit('account', 'a-1'))).toBe('/accounts?account_id=a-1');
    expect(__hitHref(hit('contact', 'c-1'))).toBe('/contacts?contact_id=c-1');
    expect(__hitHref(hit('lead', 'l-1'))).toBe('/leads?lead_id=l-1');
  });

  it('opens an opportunity on its own route', () => {
    expect(__hitHref(hit('opportunity', 'o-1'))).toBe('/deals/o-1');
  });

  it('leaves activity on the list, because there is nothing to open', () => {
    expect(__hitHref(hit('activity', 'act-1'))).toBe('/activities');
  });

  it('escapes the id rather than pasting it into the URL raw', () => {
    expect(__hitHref(hit('account', 'a b&c'))).toBe('/accounts?account_id=a%20b%26c');
  });

  it('carries an id for every type that has a detail view', () => {
    for (const t of ['account', 'contact', 'lead', 'opportunity'] as const) {
      expect(__hitHref(hit(t, 'ID-7'))).toContain('ID-7');
    }
  });
});
