/**
 * The app shows only the divisions the organisation has (Platform Admin, migration
 * 0112), mirroring `resolve_division` in src/core/division.py.
 */
import { describe, expect, it } from 'vitest';

import { canSwitchIn, effectiveDivision, enabledDivisionsOf } from './division';

const admin = (division: string, enabled?: string[]) => ({ role: 'org_admin', division, enabled_divisions: enabled });
const rep = (division: string, enabled?: string[]) => ({ role: 'sales_rep', division, enabled_divisions: enabled });

describe('org divisions', () => {
  it('treats an older backend that sends nothing as both divisions', () => {
    expect(enabledDivisionsOf({ role: 'org_admin' })).toEqual(['services', 'staffing']);
    expect(canSwitchIn(admin('services'))).toBe(true);
  });

  it('offers no division switcher when the org has one StaffMind', () => {
    expect(canSwitchIn(admin('services', ['staffing']))).toBe(false);
    expect(canSwitchIn(admin('services', ['services', 'staffing']))).toBe(true);
    expect(canSwitchIn(rep('services', ['services', 'staffing']))).toBe(false);
  });

  it('never shows an admin a StaffMind that is off, whatever they last chose', () => {
    expect(effectiveDivision(admin('services', ['staffing']), 'services')).toBe('staffing');
    expect(effectiveDivision(admin('staffing', ['services']), null)).toBe('services');
    expect(effectiveDivision(admin('services', ['services', 'staffing']), 'staffing')).toBe('staffing');
  });

  it('keeps everyone else in their own division (the server refuses one that is off)', () => {
    expect(effectiveDivision(rep('services', ['staffing']), 'staffing')).toBe('services');
  });
});
