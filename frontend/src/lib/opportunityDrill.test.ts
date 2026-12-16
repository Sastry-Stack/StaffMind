/**
 * Tombstone for the ONE opportunities drill-through builder.
 *
 * The defect class this exists to prevent: `/opportunities` silently ignores a
 * query param it does not read, so a link carrying the wrong param name shows an
 * UNFILTERED list while looking filtered. That has already happened twice in
 * this repo (`stage=` on Revenue Attainment, once before that on the grid).
 */
import { describe, expect, it } from 'vitest';
import fs from 'node:fs';
import path from 'node:path';

import {
  OPPORTUNITY_DRILL_PARAMS,
  opportunitiesHref,
} from './opportunityDrill';

const paramsOf = (href: string) =>
  new URLSearchParams(href.split('?')[1] ?? '');

describe('opportunitiesHref — the emitted vocabulary', () => {
  it('emits only names /opportunities actually reads', () => {
    const href = opportunitiesHref({
      open: true,
      hasPromise: true,
      accountId: 'acc-1',
      regionId: 'reg-1',
      closeFrom: '2026-01-01',
      closeTo: '2027-01-01',
      outcomeFrom: '2026-01-01',
      outcomeTo: '2027-01-01',
      heat: 'hot',
    });
    for (const key of paramsOf(href).keys()) {
      expect(OPPORTUNITY_DRILL_PARAMS).toContain(key);
    }
  });

  it('never emits a key for an absent value — no "=undefined" in a URL', () => {
    const href = opportunitiesHref({
      open: true,
      regionId: null,
      closeFrom: undefined,
      closeTo: '',
      accountId: null,
    });
    expect(href).not.toContain('undefined');
    expect(href).not.toContain('null');
    expect(paramsOf(href).has('region_id')).toBe(false);
    expect(paramsOf(href).has('close_date_from')).toBe(false);
    expect(paramsOf(href).has('close_date_to')).toBe(false);
  });

  it('builds a bare href when nothing is narrowed', () => {
    expect(opportunitiesHref({})).toBe('/opportunities');
  });

  it('is deterministic — same drill, same string', () => {
    const d = { open: true, hasPromise: true, regionId: 'r1' } as const;
    expect(opportunitiesHref({ ...d })).toBe(opportunitiesHref({ ...d }));
  });
});

describe('opportunitiesHref — open_only is truthiness-read', () => {
  // `Opportunities.tsx` reads this param for TRUTHINESS and the grid then does
  // `facets.open_only ? true : undefined`. So `open_only=false` would mean TRUE.
  // The only safe encodings are present-and-true, or absent.
  it('emits open_only=true when open', () => {
    expect(paramsOf(opportunitiesHref({ open: true })).get('open_only')).toBe('true');
  });

  it('OMITS open_only entirely when not open — never open_only=false', () => {
    const href = opportunitiesHref({ filter: 'closed_won' });
    expect(href).not.toContain('open_only');
  });
});

describe('opportunitiesHref — has_promise round-trips both ways', () => {
  // Unlike open_only, the grid compares `=== 'false'` explicitly, so `false` is
  // a real value here and must survive.
  it('emits has_promise=true', () => {
    expect(paramsOf(opportunitiesHref({ open: true, hasPromise: true })).get('has_promise'))
      .toBe('true');
  });

  it('emits has_promise=false rather than dropping it', () => {
    expect(paramsOf(opportunitiesHref({ open: true, hasPromise: false })).get('has_promise'))
      .toBe('false');
  });

  it('omits has_promise when not specified', () => {
    expect(opportunitiesHref({ open: true })).not.toContain('has_promise');
  });
});

describe('opportunitiesHref — the unassigned sentinel', () => {
  it('passes "unassigned" through verbatim', () => {
    // The largest bucket on the production book. The backend translates it to
    // IS NULL in region_filter_condition; the builder must not mangle it.
    expect(paramsOf(opportunitiesHref({ open: true, regionId: 'unassigned' })).get('region_id'))
      .toBe('unassigned');
  });
});

describe('opportunitiesHref — contradictions cannot be expressed', () => {
  it('rejects open + closed_won at COMPILE time (zero-row combination)', () => {
    // filter=closed_won resolves to close_outcome='won' while open_only=true
    // adds close_outcome IS NULL — ANDed, that matches nothing. A runtime guard
    // would have been discovered by a user; this is a type error.
    // @ts-expect-error open:true is not assignable alongside a closed filter
    const bad = () => opportunitiesHref({ open: true, filter: 'closed_won' });
    expect(typeof bad).toBe('function');
  });

  it('rejects hasPromise on a closed drill (a won deal is not a promise)', () => {
    // @ts-expect-error hasPromise is never on ClosedDrill
    const bad = () => opportunitiesHref({ filter: 'closed_lost', hasPromise: true });
    expect(typeof bad).toBe('function');
  });
});

describe('opportunitiesHref — the windows the cards use', () => {
  it('builds the Sales Forecast population (open + promised + closing in FY)', () => {
    const p = paramsOf(opportunitiesHref({
      open: true, hasPromise: true,
      closeFrom: '2026-04-01', closeTo: '2027-04-01',
      regionId: 'unassigned',
    }));
    expect(p.get('open_only')).toBe('true');
    expect(p.get('has_promise')).toBe('true');
    // Exclusive upper bound, passed through with no ±1 day fudge.
    expect(p.get('close_date_from')).toBe('2026-04-01');
    expect(p.get('close_date_to')).toBe('2027-04-01');
    expect(p.get('region_id')).toBe('unassigned');
  });

  it('builds Won to Date on the OUTCOME window, not the close window', () => {
    const p = paramsOf(opportunitiesHref({
      filter: 'closed_won',
      outcomeFrom: '2026-04-01', outcomeTo: '2027-04-01',
      regionId: 'r1',
    }));
    expect(p.get('filter')).toBe('closed_won');
    expect(p.get('outcome_from')).toBe('2026-04-01');
    expect(p.get('outcome_to')).toBe('2027-04-01');
    expect(p.has('close_date_from')).toBe(false);
    // `stage=` was the dead param that made this land unfiltered once already.
    expect(p.has('stage')).toBe(false);
  });

  it('degrades honestly when the server sent no window', () => {
    // Old cached payloads and mid-rollout renders carry no period_start/end.
    // The href must simply lose the window, not emit a broken one.
    const href = opportunitiesHref({
      open: true, hasPromise: true, closeFrom: undefined, closeTo: undefined,
    });
    expect(href).toBe('/opportunities?has_promise=true&open_only=true');
  });
});

describe('opportunitiesHref — owner, for the Forecast roll-up drill', () => {
  /**
   * Added 2026-12-09. The roll-up could tell you a salesperson had $4.4M in
   * pipeline and then leave you to find it by hand — `/opportunities` read no
   * owner param at all, so a link naming one person would have shown
   * everyone's deals. That silent-wrong-rows failure is the reason this module
   * exists, so the param is added to the vocabulary AND to the page's reader
   * together; the last test here is the half that can drift.
   */
  it('emits owner_user_id', () => {
    const href = opportunitiesHref({ ownerUserId: 'u-7', open: true });
    expect(paramsOf(href).get('owner_user_id')).toBe('u-7');
    expect(paramsOf(href).get('open_only')).toBe('true');
  });

  it('pairs with closed_won for the won population', () => {
    const href = opportunitiesHref({ ownerUserId: 'u-7', filter: 'closed_won' });
    expect(paramsOf(href).get('owner_user_id')).toBe('u-7');
    expect(paramsOf(href).get('filter')).toBe('closed_won');
    // Still unrepresentable together with open_only — the type forbids it and
    // the emitted href proves it.
    expect(paramsOf(href).has('open_only')).toBe(false);
  });

  it('omits the key when there is no owner (the company-plan row)', () => {
    const href = opportunitiesHref({ ownerUserId: null, open: true });
    expect(paramsOf(href).has('owner_user_id')).toBe(false);
  });

  it('/opportunities actually READS it — the half that can drift', () => {
    // A param in the vocabulary that the page never reads is exactly the dead
    // `stage=` this module was written to kill.
    const page = fs.readFileSync(
      path.resolve(__dirname, '../pages/Opportunities.tsx'), 'utf8',
    );
    expect(page).toContain("searchParams.get('owner_user_id')");
    expect(page).toMatch(/owner_user_id: ownerUserId/);
  });
});

describe('open_only reaches the grid as the Stage facet', () => {
  // Reported 2026-12-09: a reader drilled from the Forecast roll-up, saw the
  // Stage box BLANK while the list was narrowed to open deals, and a saved
  // view came back without that narrowing. `open_only` was the one drill
  // param with no control behind it. The four open stages mean the same thing
  // -- the grid derives `open_only` right back from them -- and they ARE a
  // declared facet, so the box shows them and a view keeps them.
  const page = fs.readFileSync(
    path.resolve(__dirname, '../pages/Opportunities.tsx'), 'utf8',
  );

  it('swaps open_only for the four open stages', () => {
    expect(page).toMatch(/delete merged\.open_only/);
    expect(page).toMatch(/merged\.stage = OPEN_STAGE_VALUES/);
  });

  it('derives those four from the existing set rather than retyping them', () => {
    // A second literal list of stage names is how the two silently diverge.
    expect(page).toMatch(/OPEN_STAGE_VALUES = \[\.\.\.OPP_STAGE_KEYS\]\.join\(','\)/);
  });

  it('never widens a stage the pipeline chip already picked', () => {
    // The chip's selection is NARROWER than "all open". Overwriting it would
    // show the reader more rows than the chip they clicked says.
    expect(page).toMatch(/if \(openOnly && !funnel\.stage\)/);
  });

  it('hands the grid that one composed object, not a second merge', () => {
    expect(page).toMatch(/funnelFacets=\{externalGridFacets\}/);
    expect(page).not.toMatch(/funnelFacets=\{\{ \.\.\.oppFunnelFacets/);
  });
});
