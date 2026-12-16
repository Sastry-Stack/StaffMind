/**
 * Where the division is SHOWN, and where it is CHANGED.
 *
 * Two different jobs, and they used to be one control: a Services|Staffing tab
 * pair pinned beside the logo — the most prominent position in the product,
 * for a setting only an admin may change and nobody changes twice a day.
 *
 *   CHANGE it  -> the account menu, with identity and role, where "what am I
 *                 looking at" already lives.
 *   SEE it     -> a quiet line by the wordmark, so an admin who switched to
 *                 Staffing and forgot has the answer in their peripheral
 *                 vision rather than two clicks away. Without it the product
 *                 reads as broken: "where did my opportunities go?"
 *
 * THE RULE THIS FILE PINS
 * -----------------------
 * The indicator renders only when the division could be OTHERWISE — you can
 * switch, or you are in the non-default one. For a Services-only org, which
 * is most of them, it renders nothing: a permanent "Services" label explains
 * a distinction that org does not have, and a label that is always the same
 * stops being read within a day.
 *
 * It is the kind of condition a later edit flattens to "always show", which
 * is why it is written down rather than left to the JSX.
 */

import { describe, expect, it } from 'vitest';

import { DIVISION_LABEL, canSwitchDivision } from './division';

/** Mirrors the render condition in AppLayout's sidebar header. */
const shows = (role: string, division: 'services' | 'staffing') =>
  canSwitchDivision(role) || division === 'staffing';

describe('division indicator', () => {
  it('says nothing to a Services-only org', () => {
    for (const role of ['sales_rep', 'sales_manager', 'pre_sales', 'marketing_lead']) {
      expect(shows(role, 'services')).toBe(false);
    }
  });

  it('shows for anyone inside Staffing, admin or not', () => {
    for (const role of ['recruiter', 'account_manager', 'staffing_head']) {
      expect(shows(role, 'staffing')).toBe(true);
    }
  });

  it('shows for an admin in EITHER division, because they can switch', () => {
    for (const role of ['org_admin', 'super_admin']) {
      expect(shows(role, 'services')).toBe(true);
      expect(shows(role, 'staffing')).toBe(true);
    }
  });

  it('names every division it can show', () => {
    // The collapsed rail deliberately shows NOTHING — an abbreviation nobody
    // asked for is a second thing to decode beside a logo that already
    // identifies the product. So the full label is the only thing rendered,
    // and a division without one would go unnamed.
    for (const label of Object.values(DIVISION_LABEL)) {
      expect(label.trim().length).toBeGreaterThan(0);
    }
    expect(DIVISION_LABEL.staffing).toBe('Talent Solutions');
  });
});
