
import { describe, expect, it } from 'vitest';

import { staffingCanAccess } from './division';
import { MANAGER_PLUS_ROLES, isManagerPlus } from './roles';

describe('recycle bin reachability', () => {
  it('mirrors the server DELETE_ROLES set', () => {
    expect([...MANAGER_PLUS_ROLES].sort()).toEqual(
      ['exec', 'org_admin', 'sales_manager', 'staffing_head', 'super_admin'].sort(),
    );
  });

  it.each(['sales_manager', 'staffing_head', 'exec', 'org_admin', 'super_admin'])(
    '%s may delete, so the bin must be visible to them',
    (role) => {
      expect(isManagerPlus(role)).toBe(true);
    },
  );

  it.each(['sales_rep', 'recruiter', 'account_manager', 'pre_sales', 'marketing_lead'])(
    '%s may not delete, so nothing changes for them',
    (role) => {
      expect(isManagerPlus(role)).toBe(false);
    },
  );

  it('lets a Staffing Head reach Settings, where the bin lives', () => {
    expect(staffingCanAccess('/settings', 'staffing_head')).toBe(true);
  });

  it('does not open Settings to Staffing roles that cannot delete', () => {
    expect(staffingCanAccess('/settings', 'recruiter')).toBe(false);
    expect(staffingCanAccess('/settings', 'account_manager')).toBe(false);
  });

  it('still keeps the rest of the Services StaffMind out of Staffing', () => {
    for (const role of ['staffing_head', 'recruiter', 'account_manager']) {
      expect(staffingCanAccess('/deals', role)).toBe(false);
      expect(staffingCanAccess('/forecast', role)).toBe(false);
      expect(staffingCanAccess('/book-of-business', role)).toBe(false);
    }
  });
});
