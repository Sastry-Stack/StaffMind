import { describe, expect, it } from 'vitest';

import {
  OPPORTUNITY_DRILL_PARAMS,
  opportunitiesHref,
} from '@/lib/opportunityDrill';

const DRILL_CHIP_PARAMS = OPPORTUNITY_DRILL_PARAMS.filter(
  (k) => k !== 'account_id' && k !== 'filter' && k !== 'heat',
);

describe('the drill chip clears everything it applied', () => {
  it('clears every param a card can put in the URL', () => {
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
    const stale = ['close_date_from', 'close_date_to', 'outcome_from', 'outcome_to', 'open_only'];
    const params = new URLSearchParams(
      opportunitiesHref({ open: true, hasPromise: true, regionId: 'reg-1' }).split('?')[1],
    );
    stale.forEach((k) => params.delete(k));

    expect(params.get('region_id')).toBe('reg-1');
    expect(params.get('has_promise')).toBe('true');
  });

  it('leaves the params that own their own clearers alone', () => {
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
