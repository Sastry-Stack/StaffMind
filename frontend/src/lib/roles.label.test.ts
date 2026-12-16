/**
 * One role, one name, on every screen.
 *
 * Reported 2026-12-03: Srikanth's role showed as "Head of Operations" in
 * Settings → Users but "Staffing Head" in the user menu. Same code
 * (`staffing_head`), two names, because four places turned codes into words
 * — two label lists and two "split on _ and capitalise" helpers. They now all
 * read `USER_ROLE_LABEL`.
 */
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

import { describe, expect, it } from 'vitest';

import { STAFFING_ROLE_LABEL } from '@/components/staffing/staffingShared';

import { USER_ROLE_LABEL, roleLabel } from './roles';

const src = (p: string) => readFileSync(resolve(__dirname, '..', p), 'utf8');

describe('role names', () => {
  it('calls staffing_head "Head of Operations" everywhere', () => {
    expect(roleLabel('staffing_head')).toBe('Head of Operations');
    expect(STAFFING_ROLE_LABEL.staffing_head).toBe('Head of Operations');
  });

  it('names the roles the code would get wrong', () => {
    expect(roleLabel('exec')).toBe('Executive');
    expect(roleLabel('pre_sales')).toBe('Pre-Sales');
    expect(roleLabel('delivery_pmo_user')).toBe('Delivery PMO');
  });

  it('falls back to readable words for an unknown code, and a dash for none', () => {
    expect(roleLabel('future_role')).toBe('Future Role');
    expect(roleLabel(null)).toBe('—');
  });

  it('is the Staffing list too, not a copy of it', () => {
    for (const [code, name] of Object.entries(STAFFING_ROLE_LABEL)) {
      expect(name).toBe(USER_ROLE_LABEL[code]);
    }
  });

  it('leaves no screen building a role name from its code', () => {
    // The user menu and the user pickers each had their own split('_') helper.
    for (const file of ['components/layout/AppLayout.tsx', 'components/pickers/index.tsx']) {
      expect(src(file)).not.toMatch(/role\.split\('_'\)/);
      expect(src(file)).toMatch(/roleLabel\(/);
    }
    // Settings' role list takes every name from the shared list.
    expect(src('pages/Settings.tsx')).not.toMatch(/label: 'Head of Operations'/);
  });
});
