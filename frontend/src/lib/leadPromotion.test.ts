import { describe, expect, it } from 'vitest';

import { OPPORTUNITY_NAME_MAX, opportunityNameFromLead } from './leadPromotion';

describe('opportunityNameFromLead', () => {
  it('carries the lead subject through unchanged', () => {
    expect(opportunityNameFromLead('ANZ Worldline — payments modernization'))
      .toBe('ANZ Worldline — payments modernization');
  });

  it('adds no "Opportunity from" prefix', () => {
    // The regression this replaced: every promoted deal was named
    // "Opportunity from <subject>", which restated the record type and pushed
    // the customer's own words past the truncation point in lists and cards.
    expect(opportunityNameFromLead('TEst 1')).toBe('TEst 1');
    expect(opportunityNameFromLead('TEst 1')).not.toMatch(/^Opportunity from/);
  });

  it('trims surrounding whitespace', () => {
    expect(opportunityNameFromLead('  Cloud migration RFI  ')).toBe('Cloud migration RFI');
  });

  it('clips to the column width instead of failing the promote', () => {
    // A lead subject may be 500 characters; opportunities.name is 255. Clipping
    // keeps the promote working — the name is an editable label and the lead
    // keeps its full subject — where refusing would be a dead end.
    const long = 'x'.repeat(400);
    expect(opportunityNameFromLead(long)).toHaveLength(OPPORTUNITY_NAME_MAX);
  });

  it('measures the limit AFTER trimming, not before', () => {
    const padded = `${' '.repeat(50)}${'y'.repeat(250)}${' '.repeat(50)}`;
    // Trim first: 250 real characters fit, so nothing should be lost to
    // whitespace that was never part of the name.
    expect(opportunityNameFromLead(padded)).toBe('y'.repeat(250));
  });
});
