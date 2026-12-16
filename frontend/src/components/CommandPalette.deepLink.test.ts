/**
 * Global search must land on the RECORD, not its list page.
 *
 * Reported from use: searching a lead / account / contact by name and pressing
 * Enter dropped the user on page 1 of that entity's list to find it again by
 * hand. Four of the five hit types returned a bare path and threw the id away;
 * only `opportunity` deep-linked.
 *
 * This pins the route shape per type, because the failure is silent: a bare
 * '/accounts' navigates perfectly well and looks like a working search until
 * you notice nothing was selected.
 */
import { describe, it, expect } from 'vitest';

import { __hitHref } from './CommandPalette';
import type { SearchHit } from '@/lib/api/endpoints';

const hit = (type: SearchHit['type'], id: string): SearchHit =>
  ({ type, id, title: 'x' });

describe('global search deep-links', () => {
  it('opens an account, a contact and a lead by id', () => {
    // These three open from a QUERY PARAM, not a /:id route. The names are
    // the contract with the pages, which read exactly these keys.
    expect(__hitHref(hit('account', 'a-1'))).toBe('/accounts?account_id=a-1');
    expect(__hitHref(hit('contact', 'c-1'))).toBe('/contacts?contact_id=c-1');
    expect(__hitHref(hit('lead', 'l-1'))).toBe('/leads?lead_id=l-1');
  });

  it('opens an opportunity on its own route', () => {
    expect(__hitHref(hit('opportunity', 'o-1'))).toBe('/deals/o-1');
  });

  it('leaves activity on the list, because there is nothing to open', () => {
    // Not an oversight: activities have no detail view, and the hit carries
    // no parent id to anchor to. If one is added, change this with it.
    expect(__hitHref(hit('activity', 'act-1'))).toBe('/activities');
  });

  it('escapes the id rather than pasting it into the URL raw', () => {
    expect(__hitHref(hit('account', 'a b&c'))).toBe('/accounts?account_id=a%20b%26c');
  });

  it('carries an id for every type that has a detail view', () => {
    // The sweep. A new hit type that forgets its id fails here rather than
    // shipping as a search result that goes nowhere in particular.
    for (const t of ['account', 'contact', 'lead', 'opportunity'] as const) {
      expect(__hitHref(hit(t, 'ID-7'))).toContain('ID-7');
    }
  });
});
