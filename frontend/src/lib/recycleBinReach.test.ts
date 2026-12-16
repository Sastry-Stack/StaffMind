/**
 * Whoever may delete must be able to reach the recycle bin.
 *
 * THE PROMISE AND THE DEAD END
 * ----------------------------
 * Rule 13's soft-delete is only "fully recoverable" if the person who pressed
 * Delete can get to the thing that undoes it. The server already agrees:
 * `RecycleBinService._gate` admits `DELETE_ROLES`, which is manager+.
 *
 * The UI gated the Deleted records tab on USER_ADMIN_ROLES instead — a
 * narrower set. Two roles could therefore delete and never undelete:
 *
 *   sales_manager  — in DELETE_ROLES since rule 13 was written;
 *   staffing_head  — added to DELETE_ROLES by the Staffing branch, and
 *                    additionally unable to open /settings at all, because
 *                    STAFFING_PATHS stops at the five Staffing screens.
 *
 * The Staffing case is the louder one (no route, no tab), but the Services one
 * is the same defect and was there first.
 *
 * The UI only hides what a user cannot do — the server is the real gate. That
 * is exactly why the hiding has to mirror it: hiding MORE than the server does
 * is not caution, it is a feature nobody can reach.
 */

import { describe, expect, it } from 'vitest';

import { staffingCanAccess } from './division';
import { MANAGER_PLUS_ROLES, isManagerPlus } from './roles';

describe('recycle bin reachability', () => {
  it('mirrors the server DELETE_ROLES set', () => {
    // services/base.py DELETE_ROLES, verbatim.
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
