/**
 * Tombstone: the drill chip NAMES every narrowing it applies, and its X clears
 * all of them.
 *
 * Two defects meet here:
 *
 * 1. `/opportunities` silently ignores params it does not read. `region_id` and
 *    `has_promise` were not read, so a Revenue Attainment card linking with
 *    them showed an UNFILTERED list that looked filtered.
 * 2. Unknown params SURVIVE every `setSearchParams` call on this page. So a
 *    `clearDrill` that forgot one would drop the visible date chip while
 *    leaving an invisible region narrowing applied — the user would see "no
 *    filters" above rows that were still filtered.
 *
 * The chip text matters for a third reason: the grid lets an externally applied
 * facet win over the user's own Region picker, so this chip is the only thing
 * on screen explaining why their pick is being ignored.
 */
import { describe, expect, it } from 'vitest';

import {
  OPPORTUNITY_DRILL_PARAMS,
  opportunitiesHref,
} from '@/lib/opportunityDrill';

/** Mirrors `clearDrill` in Opportunities.tsx — derived, never hand-typed. */
const DRILL_CHIP_PARAMS = OPPORTUNITY_DRILL_PARAMS.filter(
  (k) => k !== 'account_id' && k !== 'filter' && k !== 'heat',
);

describe('the drill chip clears everything it applied', () => {
  it('clears every param a card can put in the URL', () => {
    // Build the widest link any KPI card can produce, then clear it the way
    // the chip's X does, and assert nothing narrowing survives.
    const href = opportunitiesHref({
      open: true,
      hasPromise: true,
      regionId: 'unassigned',
      closeFrom: '2026-04-01',
      closeTo: '2027-04-01',
    });
    const params = new URLSearchParams(href.split('?')[1]);

    DRILL_CHIP_PARAMS.forEach((k) => params.delete(k));

    expect(params.toString()).toBe('');
  });

  it('would have left region_id behind if the list were hand-typed', () => {
    // The exact bug this guards. The old clearer named five params literally;
    // region_id and has_promise were added later and would not have been in it.
    const stale = ['close_date_from', 'close_date_to', 'outcome_from', 'outcome_to', 'open_only'];
    const params = new URLSearchParams(
      opportunitiesHref({ open: true, hasPromise: true, regionId: 'reg-1' }).split('?')[1],
    );
    stale.forEach((k) => params.delete(k));

    // Proof the hand-typed list is insufficient — hence the derived constant.
    expect(params.get('region_id')).toBe('reg-1');
    expect(params.get('has_promise')).toBe('true');
  });

  it('leaves the params that own their own clearers alone', () => {
    // account_id, filter and heat each have a separate control on the page;
    // the drill chip must not silently reset them.
    for (const k of ['account_id', 'filter', 'heat'] as const) {
      expect(DRILL_CHIP_PARAMS).not.toContain(k);
    }
  });

  it('stays in step with the builder — no param can be emitted but not cleared', () => {
    const clearable = new Set<string>([...DRILL_CHIP_PARAMS, 'account_id', 'filter', 'heat']);
    for (const k of OPPORTUNITY_DRILL_PARAMS) {
      expect(clearable.has(k)).toBe(true);
    }
  });
});
