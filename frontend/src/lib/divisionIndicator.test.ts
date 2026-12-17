
import { describe, expect, it } from 'vitest';

import { DIVISION_LABEL, canSwitchDivision } from './division';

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
    for (const label of Object.values(DIVISION_LABEL)) {
      expect(label.trim().length).toBeGreaterThan(0);
    }
    expect(DIVISION_LABEL.staffing).toBe('Talent Solutions');
  });
});
