import { describe, expect, it } from 'vitest';

import { OPPORTUNITY_NAME_MAX, opportunityNameFromLead } from './leadPromotion';

describe('opportunityNameFromLead', () => {
  it('carries the lead subject through unchanged', () => {
    expect(opportunityNameFromLead('ANZ Worldline — payments modernization'))
      .toBe('ANZ Worldline — payments modernization');
  });

  it('adds no "Opportunity from" prefix', () => {
    expect(opportunityNameFromLead('TEst 1')).toBe('TEst 1');
    expect(opportunityNameFromLead('TEst 1')).not.toMatch(/^Opportunity from/);
  });

  it('trims surrounding whitespace', () => {
    expect(opportunityNameFromLead('  Cloud migration RFI  ')).toBe('Cloud migration RFI');
  });

  it('clips to the column width instead of failing the promote', () => {
    const long = 'x'.repeat(400);
    expect(opportunityNameFromLead(long)).toHaveLength(OPPORTUNITY_NAME_MAX);
  });

  it('measures the limit AFTER trimming, not before', () => {
    const padded = `${' '.repeat(50)}${'y'.repeat(250)}${' '.repeat(50)}`;
    expect(opportunityNameFromLead(padded)).toBe('y'.repeat(250));
  });
});
