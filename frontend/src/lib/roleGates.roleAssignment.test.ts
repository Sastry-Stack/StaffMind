/**
 * The "no role yet" predicate.
 *
 * Small surface, two decisions in it that are easy to reverse by accident:
 * it treats an ABSENT field as approved (fail-open, deliberately, because
 * this is UX and the server is the control), and it treats everything that
 * is not exactly 'approved' as needing a role (fail-closed on VALUES, so a
 * status nobody has thought of yet draws the wall rather than slipping past).
 *
 * Those two pull in opposite directions on purpose, which is exactly why they
 * are worth pinning.
 */
import { describe, it, expect } from 'vitest';
import { needsRoleAssignment } from './roleGates';

describe('needsRoleAssignment', () => {
  it('lets an approved user through', () => {
    expect(needsRoleAssignment({ approval_status: 'approved' })).toBe(false);
  });

  it('walls a pending user', () => {
    expect(needsRoleAssignment({ approval_status: 'pending' })).toBe(true);
  });

  it('walls a rejected user', () => {
    expect(needsRoleAssignment({ approval_status: 'rejected' })).toBe(true);
  });

  it('walls a status nobody has thought of yet', () => {
    // Deny-by-default on the VALUE. The server gate is spelled the same way
    // (`!= approved`), so a new status added on one side cannot quietly mean
    // "allowed" on the other.
    expect(needsRoleAssignment({ approval_status: 'suspended' })).toBe(true);
    expect(needsRoleAssignment({ approval_status: '' })).toBe(true);
  });

  it('does NOT wall when the field is absent', () => {
    // THE fail-open case, and it is intentional. A frontend running against a
    // backend that predates the field would otherwise wall out every single
    // user of the product — a self-inflicted outage in the name of a check
    // the server performs anyway.
    expect(needsRoleAssignment({})).toBe(false);
    expect(needsRoleAssignment(undefined)).toBe(false);
    expect(needsRoleAssignment(null)).toBe(false);
  });

  it('is not fooled by casing or padding', () => {
    // The column is written by the server from an enum, so these should never
    // occur — but if one did, drawing the wall is the safe answer and this
    // records that it does.
    expect(needsRoleAssignment({ approval_status: 'Approved' })).toBe(true);
    expect(needsRoleAssignment({ approval_status: ' approved' })).toBe(true);
  });
});
