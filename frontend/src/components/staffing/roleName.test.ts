
import { describe, expect, it } from 'vitest';

import { mirrorsRequirementName, roleNameFor } from './roleName';

describe('role name mirror', () => {
  it('shows the requirement name in an untouched first role', () => {
    expect(roleNameFor(0, '', 'Java backend developers', false, 1)).toBe('Java backend developers');
  });

  it('stops mirroring the moment the role is typed', () => {
    expect(roleNameFor(0, 'Java Developer', 'Java backend developers', true, 1)).toBe(
      'Java Developer',
    );
  });

  it('keeps mirroring an EMPTY typed value until it is touched', () => {
    expect(roleNameFor(0, '', 'Mainframe modernization', true, 1)).toBe('');
  });

  it('never mirrors onto a second role', () => {
    expect(mirrorsRequirementName(1, false, 2)).toBe(false);
    expect(roleNameFor(1, '', 'Mainframe modernization', false, 2)).toBe('');
  });

  it('stops mirroring the first role once a second exists', () => {
    expect(mirrorsRequirementName(0, false, 2)).toBe(false);
  });

  it('mirrors only the FIRST role, whatever the count', () => {
    for (const i of [1, 2, 3]) {
      expect(mirrorsRequirementName(i, false, 1)).toBe(false);
    }
  });
});
