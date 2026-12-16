/**
 * The mirror between a requirement's name and its first role's.
 *
 * WHAT THIS REPLACED
 * ------------------
 * One name field, written by the server to BOTH levels: a requirement called
 * "JAVA Application" holding a role called "JAVA Application". The two levels
 * only became visible, and separately settable, on the detail page afterwards,
 * where "+ Add role" asks for a role name on its own.
 *
 * The fix is two fields where the second follows the first until it is typed.
 * Each test below is a way that could go wrong in a manner the user notices.
 */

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
    // Clearing the field is not the same as never having used it. Once the
    // user has typed, the field is theirs — re-mirroring over an empty box
    // would put words back that they just deleted.
    expect(roleNameFor(0, '', 'Mainframe modernization', true, 1)).toBe('');
  });

  it('never mirrors onto a second role', () => {
    // Two roles mean the levels genuinely differ, and "QA Engineer" is not
    // what the engagement is called.
    expect(mirrorsRequirementName(1, false, 2)).toBe(false);
    expect(roleNameFor(1, '', 'Mainframe modernization', false, 2)).toBe('');
  });

  it('stops mirroring the first role once a second exists', () => {
    // THE TRAP: without this, adding a second role would blank the first
    // role's visible name — a field emptying itself because of a click made
    // somewhere else on the form. The dialogs commit the mirrored value into
    // the row before appending, and this is the rule that makes that
    // necessary rather than optional.
    expect(mirrorsRequirementName(0, false, 2)).toBe(false);
  });

  it('mirrors only the FIRST role, whatever the count', () => {
    for (const i of [1, 2, 3]) {
      expect(mirrorsRequirementName(i, false, 1)).toBe(false);
    }
  });
});
